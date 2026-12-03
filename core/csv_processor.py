from dataclasses import dataclass

import pandas as pd

from core.data_manager import (
    CENTRO_COLUMN,
    DEBITO_COLUMN,
    IDENTIFIERS,
    centro_flag,
    debito_flag,
    detect_model,
    extract_text,
    identifier_column,
    identifier_fields,
    load_identifiers,
    load_layout,
    load_table,
    normalize_identifier,
    supply_column,
)
from core.labels import column_label

MODEL_COLUMN = 'modelo'
FILE_COLUMN = 'arquivo'
DISCARDED_COLUMNS = [FILE_COLUMN, 'identificador', 'motivo']
NOTICE_COLUMNS = [FILE_COLUMN, 'identificador', 'observacao']

REASON_OTHER_LOCATION = 'Identificador de outro local'
REASON_OTHER_DEBIT = 'Identificador de outro tipo de débito'
METER_COLUMNS = ['hidrometro', 'medidor']
EXPECTED_REASONS = {REASON_OTHER_LOCATION, REASON_OTHER_DEBIT}


@dataclass
class ProcessingResult:
    invoices: pd.DataFrame
    """Faturas reconhecidas, na ordem do cadastro de identificadores (com o nome do PDF de origem)."""
    discarded: pd.DataFrame
    """PDFs enviados que ficaram de fora, com o motivo."""
    missing: pd.DataFrame
    """Identificadores cadastrados para o local/débito que não tiveram nenhuma fatura no lote."""
    notices: pd.DataFrame
    """Faturas incluídas que merecem conferência: identificadas pelo fornecimento ou com fornecimento diferente do cadastro."""


@dataclass
class Resolution:
    identifier: str
    """Identificador principal (UC/RGI) do registro do cadastro, normalizado; vazio se a fatura não casou com nenhum."""
    matched_by: str | None
    """Campo da fatura que casou com o cadastro (ex.: 'rgi' ou 'fornecimento')."""
    row: pd.Series | None


class IdentifierResolver:
    """Encontra o registro do cadastro a que a fatura pertence.

    Procura pelo identificador principal (UC/RGI) e, se ele não foi lido no PDF ou não está
    cadastrado, pelo fornecimento. A busca é no cadastro inteiro, e não só no local/débito
    selecionado, para que o motivo do descarte seja preciso ("outro local" e não "não cadastrado").
    """

    def __init__(self, utility):
        registered = load_table(IDENTIFIERS, utility)
        self.id_column = identifier_column(utility)
        self.fields = identifier_fields(utility)
        self.rows_by_field = {
            field: {
                normalize_identifier(row[field]): row
                for _, row in registered.iterrows()
                if normalize_identifier(row[field])
            }
            for field in self.fields
        }

    def resolve(self, invoice_data):
        for field in self.fields:
            value = normalize_identifier(invoice_data.get(field, ''))
            row = self.rows_by_field[field].get(value) if value else None
            if row is not None:
                return Resolution(normalize_identifier(row[self.id_column]), field, row)
        return Resolution('', None, None)

    def read_values(self, invoice_data):
        """Identificadores lidos no PDF, para exibir na conferência (ex.: 'RGI 123 · Fornecimento 456')."""
        values = [
            f'{column_label(field)} {normalize_identifier(invoice_data.get(field, ""))}'
            for field in self.fields
            if normalize_identifier(invoice_data.get(field, ''))
        ]
        return ' · '.join(values)

    def missing_reason(self, invoice_data):
        names = '/'.join(column_label(field) for field in self.fields)
        if not self.read_values(invoice_data):
            return f'{names} não encontrado no PDF (formato de fatura não reconhecido pelo layout)'
        return f'{names} não cadastrado em Identificadores'


def process_csv(invoices, utility_company, location, layout, tipo_debito=None):
    """Extrai os campos das faturas do local (e tipo de débito, se informado).

    Confere o lote nos dois sentidos, para que nada suma sem aviso: PDFs que não casaram
    com o cadastro e identificadores cadastrados que ficaram sem fatura.
    """
    try:
        layout_models = load_layout(utility_company, layout)
        identifiers_dataframe = load_identifiers(utility_company, location, tipo_debito)

        id_column = identifier_column(utility_company)
        supply = supply_column(utility_company)
        id_fields = identifier_fields(utility_company)

        if id_column not in identifiers_dataframe.columns:
            available_columns = ', '.join(identifiers_dataframe.columns)
            raise ValueError(f'A coluna "{id_column}" não foi encontrada. Colunas presentes: {available_columns}')

        for model, patterns in layout_models.items():
            if not set(id_fields) & set(patterns['field_name']):
                raise ValueError(f'O modelo "{model}" não tem nenhum campo de identificação ({", ".join(id_fields)}).')

        ordered_identifiers = identifiers_dataframe[id_column].map(normalize_identifier).tolist()
        identifier_position = {identifier: position for position, identifier in reversed(list(enumerate(ordered_identifiers)))}
        resolver = IdentifierResolver(utility_company)

        show_model = len(layout_models) > 1
        model_fields = list(dict.fromkeys(field for patterns in layout_models.values() for field in patterns['field_name']))
        # O identificador principal sempre aparece, mesmo que nenhum modelo o leia: ele é preenchido pelo cadastro.
        columns = [FILE_COLUMN] + list(dict.fromkeys([id_column] + model_fields)) + [DEBITO_COLUMN]
        if show_model:
            columns.append(MODEL_COLUMN)

        extracted_invoices_data = []
        discarded = []
        notices = []
        for invoice_file in invoices:
            model, parsed_invoice_data = detect_model(layout_models, extract_text(invoice_file), invoice_file.name, utility_company)
            resolution = resolver.resolve(parsed_invoice_data)

            if resolution.identifier not in identifier_position:
                discarded.append({
                    FILE_COLUMN: invoice_file.name,
                    'identificador': resolution.identifier or resolver.read_values(parsed_invoice_data),
                    'motivo': _discard_reason(resolution, resolver, parsed_invoice_data, location, tipo_debito),
                })
                continue

            notice = _notice(resolution, parsed_invoice_data, id_column, supply)
            if notice:
                notices.append({FILE_COLUMN: invoice_file.name, 'identificador': resolution.identifier, 'observacao': notice})

            for field in id_fields:
                if field in parsed_invoice_data:
                    parsed_invoice_data[field] = normalize_identifier(parsed_invoice_data[field])
            parsed_invoice_data[id_column] = resolution.identifier
            parsed_invoice_data[DEBITO_COLUMN] = resolution.row[DEBITO_COLUMN]
            parsed_invoice_data[FILE_COLUMN] = invoice_file.name
            if show_model:
                parsed_invoice_data[MODEL_COLUMN] = model
            extracted_invoices_data.append(parsed_invoice_data)

        results_dataframe = pd.DataFrame(extracted_invoices_data, columns=columns).fillna('')
        results_dataframe['sorter_column'] = results_dataframe[id_column].map(identifier_position)
        results_dataframe = results_dataframe.sort_values('sorter_column', kind='stable').drop(columns=['sorter_column']).reset_index(drop=True)

        found = set(results_dataframe[id_column])
        normalized_registered = identifiers_dataframe[id_column].map(normalize_identifier)
        missing = identifiers_dataframe[~normalized_registered.isin(found)].reset_index(drop=True)

        return ProcessingResult(
            invoices=results_dataframe,
            discarded=pd.DataFrame(discarded, columns=DISCARDED_COLUMNS),
            missing=missing,
            notices=pd.DataFrame(notices, columns=NOTICE_COLUMNS),
        )

    except Exception as application_error:
        raise Exception(f'Ocorreu um erro durante o processamento das faturas: {str(application_error)}')


def spreadsheet_dataframe(invoices, utility):
    """Faturas no formato da planilha de saída: colunas fixas, na ordem combinada, com os nomes de exportação."""
    id_column = identifier_column(utility)
    meter = next((column for column in METER_COLUMNS if column in invoices.columns), METER_COLUMNS[0])
    labels = {
        'num_fatura': 'Nº da Fatura',
        id_column: column_label(id_column),
        meter: column_label(meter),
        'valor': 'Valor',
        'consumo': 'Consumo',
        'vencimento': 'Data de Vencimento',
        DEBITO_COLUMN: 'Débito Automático',
        'retencao': 'Retenção IR',
    }
    return invoices.reindex(columns=list(labels), fill_value='').rename(columns=labels)


def _discard_reason(resolution, resolver, invoice_data, location, tipo_debito):
    row = resolution.row
    if row is None:
        return resolver.missing_reason(invoice_data)
    if row[CENTRO_COLUMN] != centro_flag(location):
        return REASON_OTHER_LOCATION
    if tipo_debito is not None and row[DEBITO_COLUMN] != debito_flag(tipo_debito):
        return REASON_OTHER_DEBIT
    return 'Fora do cadastro do local selecionado'


def _notice(resolution, invoice_data, id_column, supply):
    """Observação para conferência quando a fatura foi aceita por um caminho menos óbvio."""
    if not supply:
        return ''
    read_id = normalize_identifier(invoice_data.get(id_column, ''))
    read_supply = normalize_identifier(invoice_data.get(supply, ''))
    registered_supply = normalize_identifier(resolution.row[supply])

    if resolution.matched_by == supply:
        if read_id:
            return f'Identificada pelo fornecimento: o {column_label(id_column)} lido no PDF ({read_id}) não está cadastrado'
        return f'Identificada pelo fornecimento: o {column_label(id_column)} não aparece no PDF'
    if read_supply and registered_supply and read_supply != registered_supply:
        return f'Fornecimento do PDF ({read_supply}) diferente do cadastrado ({registered_supply})'
    if read_supply and not registered_supply:
        return f'Fornecimento {read_supply} ainda não cadastrado em Identificadores'
    return ''
