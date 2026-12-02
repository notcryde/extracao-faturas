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
    load_identifiers,
    load_layout,
    load_table,
    normalize_identifier,
)

MODEL_COLUMN = 'modelo'
FILE_COLUMN = 'arquivo'
DISCARDED_COLUMNS = [FILE_COLUMN, 'identificador', 'motivo']

REASON_OTHER_LOCATION = 'Identificador de outro local'
REASON_OTHER_DEBIT = 'Identificador de outro tipo de débito'
EXPECTED_REASONS = {REASON_OTHER_LOCATION, REASON_OTHER_DEBIT}


@dataclass
class ProcessingResult:
    invoices: pd.DataFrame
    """Faturas reconhecidas, na ordem do cadastro de identificadores (com o nome do PDF de origem)."""
    discarded: pd.DataFrame
    """PDFs enviados que ficaram de fora, com o motivo."""
    missing: pd.DataFrame
    """Identificadores cadastrados para o local/débito que não tiveram nenhuma fatura no lote."""


def process_csv(invoices, utility_company, location, layout, tipo_debito=None):
    """Extrai os campos das faturas do local (e tipo de débito, se informado).

    Confere o lote nos dois sentidos, para que nada suma sem aviso: PDFs que não casaram
    com o cadastro e identificadores cadastrados que ficaram sem fatura.
    """
    try:
        layout_models = load_layout(utility_company, layout)
        identifiers_dataframe = load_identifiers(utility_company, location, tipo_debito)

        id_column = identifier_column(utility_company)

        if id_column not in identifiers_dataframe.columns:
            available_columns = ', '.join(identifiers_dataframe.columns)
            raise ValueError(f'A coluna "{id_column}" não foi encontrada. Colunas presentes: {available_columns}')

        for model, patterns in layout_models.items():
            if id_column not in set(patterns['field_name']):
                raise ValueError(f'O modelo "{model}" não tem o campo de identificador {id_column}.')

        ordered_identifiers = identifiers_dataframe[id_column].map(normalize_identifier).tolist()
        identifier_position = {identifier: position for position, identifier in reversed(list(enumerate(ordered_identifiers)))}
        discard_reason = _discard_reasons(utility_company, location, tipo_debito)

        show_model = len(layout_models) > 1
        columns = [FILE_COLUMN] + list(dict.fromkeys(field for patterns in layout_models.values() for field in patterns['field_name']))
        if show_model:
            columns.append(MODEL_COLUMN)

        extracted_invoices_data = []
        discarded = []
        for invoice_file in invoices:
            model, parsed_invoice_data = detect_model(layout_models, extract_text(invoice_file), invoice_file.name, utility_company)
            identifier = normalize_identifier(parsed_invoice_data[id_column])

            if identifier not in identifier_position:
                discarded.append({FILE_COLUMN: invoice_file.name, 'identificador': identifier, 'motivo': discard_reason(identifier)})
                continue

            parsed_invoice_data[id_column] = identifier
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
        )

    except Exception as application_error:
        raise Exception(f'Ocorreu um erro durante o processamento das faturas: {str(application_error)}')


def _discard_reasons(utility_company, location, tipo_debito):
    id_column = identifier_column(utility_company)
    registered = load_table(IDENTIFIERS, utility_company)
    flags_by_identifier = {
        normalize_identifier(row[id_column]): row
        for _, row in registered.iterrows()
    }

    def reason(identifier):
        if not identifier:
            return f'{id_column.upper()} não encontrado no PDF (formato de fatura não reconhecido pelo layout)'
        row = flags_by_identifier.get(identifier)
        if row is None:
            return f'{id_column.upper()} não cadastrado em Identificadores'
        if row[CENTRO_COLUMN] != centro_flag(location):
            return REASON_OTHER_LOCATION
        if tipo_debito is not None and row[DEBITO_COLUMN] != debito_flag(tipo_debito):
            return REASON_OTHER_DEBIT
        return 'Fora do cadastro do local selecionado'

    return reason
