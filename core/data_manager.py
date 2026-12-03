import os
import re

import pandas as pd
import pdfplumber

from core.labels import column_label

UTILITIES = ['EDP', 'Sabesp']
LOCATIONS = ['SEDIS', 'Centros Comunitários']
DEBIT_TYPES = ['Manual', 'Automático']

FLAG_OPTIONS = ['SIM', 'NÃO']
CENTRO_COLUMN = 'eh_centro_comunitario'
DEBITO_COLUMN = 'debito_automatico'
FLAG_COLUMNS = [CENTRO_COLUMN, DEBITO_COLUMN]
FLAG_ALIASES = {'S': 'SIM', 'N': 'NÃO', 'NAO': 'NÃO'}

SUPPLY_COLUMN = 'fornecimento'

SOURCE_COLUMN = 'origem'
SOURCE_TEXT = 'texto'
SOURCE_FILE = 'arquivo'

IDENTIFIERS = 'identificadores'
FICHAS = 'fichas'
LAYOUTS = 'layouts'
MODELS = 'modelos'

# 'editable': aparece no Gerenciador de Planilhas. Layouts e modelos são configuração
# técnica da leitura dos PDFs e ficam fora da interface.
TABLES = {
    IDENTIFIERS: {
        'label': 'Identificadores',
        'description': 'Cada UC/RGI com a ficha e ação a que pertence, se é de centro comunitário e se tem débito automático. '
                       'Na Sabesp, o fornecimento identifica a fatura quando o RGI não aparece no PDF.',
        'path': 'data/identificadores/identificadores_{utility}.csv',
        'editable': True,
        'optional': [SUPPLY_COLUMN],
    },
    FICHAS: {
        'label': 'Fichas',
        'description': 'Dados orçamentários de cada ficha/ação usados no relatório: dotação, secretaria, empenho e AF.',
        'path': 'data/fichas/fichas_{utility}.csv',
        'editable': True,
        'columns': ['ficha', 'dotacao', 'acao', 'secretaria', 'empenho', 'af'],
        'key': ['ficha', 'acao'],
        'optional': ['dotacao', 'secretaria', 'empenho', 'af'],
    },
    LAYOUTS: {
        'label': 'Layouts',
        'path': 'data/layouts/layouts_{utility}.csv',
        'editable': False,
        'columns': ['layout', 'modelo'],
        'key': ['layout', 'modelo'],
    },
    MODELS: {
        'label': 'Campos das faturas',
        'path': 'data/faturas/{utility}/{model}.csv',
        'editable': False,
        'columns': ['field_name', 'regex_pattern', SOURCE_COLUMN],
        'key': ['field_name'],
    },
}

EDITABLE_TABLES = [table for table, spec in TABLES.items() if spec['editable']]


def identifier_column(utility):
    return 'uc' if utility == 'EDP' else 'rgi'


def supply_column(utility):
    """Identificador alternativo, usado quando o principal não aparece na fatura (ex.: Sabesp grupo 2, que só mostra o fornecimento)."""
    return SUPPLY_COLUMN if utility == 'Sabesp' else None


def identifier_fields(utility):
    """Campos que identificam a fatura, em ordem de prioridade."""
    return [column for column in (identifier_column(utility), supply_column(utility)) if column]


def normalize_identifier(value):
    return re.sub(r'[\s.-]', '', str(value)).lstrip('0')


def parse_currency(value):
    """Converte valores no formato brasileiro ('1.039,21', '1 039,21') em float; vazio ou inválido vira 0."""
    if value is None or pd.isna(value):
        return 0.0
    cleaned = re.sub(r'\s', '', str(value)).replace('.', '').replace(',', '.')
    try:
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0


def centro_flag(location):
    return 'SIM' if location == 'Centros Comunitários' else 'NÃO'


def debito_flag(tipo_debito):
    return 'SIM' if tipo_debito == 'Automático' else 'NÃO'


def required_invoice_fields(utility):
    return [identifier_column(utility), 'valor', 'vencimento']


def table_columns(table, utility=None):
    if table == IDENTIFIERS:
        return ['ficha', 'acao'] + identifier_fields(utility) + FLAG_COLUMNS
    return TABLES[table]['columns']


def table_key(table, utility=None):
    if table == IDENTIFIERS:
        return [identifier_column(utility)]
    return TABLES[table]['key']


def resolve_path(table, utility, model=None):
    return TABLES[table]['path'].format(utility=utility.lower(), model=model)


# Identificadores

def load_identifiers(utility, location, tipo_debito=None):
    """Identificadores do local (e, se informado, do tipo de débito), sem as colunas SIM/NÃO."""
    path = resolve_path(IDENTIFIERS, utility)
    if not os.path.exists(path):
        raise FileNotFoundError(f'O arquivo de identificadores não foi encontrado no caminho: {path}')
    # Identificadores como texto: lidos como número, um fornecimento vazio vira NaN e transforma a coluna em float.
    dataframe = pd.read_csv(path, dtype={column: str for column in identifier_fields(utility)})
    dataframe.columns = dataframe.columns.str.strip().str.lower()

    filters = {CENTRO_COLUMN: centro_flag(location)}
    if tipo_debito is not None:
        filters[DEBITO_COLUMN] = debito_flag(tipo_debito)

    for column, expected in filters.items():
        if column not in dataframe.columns:
            raise ValueError(f'A coluna "{column}" não foi encontrada em {path}')
        flags = dataframe[column].fillna('').astype(str).str.strip().str.upper()
        dataframe = dataframe[flags == expected]

    for column in identifier_fields(utility):
        if column in dataframe.columns:
            dataframe[column] = dataframe[column].fillna('').str.strip()

    return dataframe.drop(columns=[c for c in FLAG_COLUMNS if c in dataframe.columns]).reset_index(drop=True)


# Layouts e modelos
#
# O layout é o que o usuário escolhe ao processar (ex.: Sabesp "Novo"). Cada layout reúne
# um ou mais modelos (ex.: grupo_1 e grupo_2), e cada modelo é um arquivo com as expressões
# que leem os campos da fatura. Cada PDF é lido pelo modelo do layout que melhor se encaixa nele.

def list_layouts(utility):
    return list(dict.fromkeys(load_table(LAYOUTS, utility)['layout']))


def load_patterns(utility, model):
    path = resolve_path(MODELS, utility, model)
    if not os.path.exists(path):
        raise FileNotFoundError(f'O modelo "{model}" da {utility} não foi encontrado ({path}).')
    return load_table(MODELS, utility, model)


def layout_models(utility, layout):
    layouts = load_table(LAYOUTS, utility)
    return layouts.loc[layouts['layout'] == layout, 'modelo'].tolist()


def load_layout(utility, layout):
    models = layout_models(utility, layout)
    if not models:
        raise ValueError(f'O layout "{layout}" da {utility} não tem modelos cadastrados.')
    return {model: load_patterns(utility, model) for model in models}


# PDF

def extract_text(pdf_file):
    pdf_file.seek(0)
    with pdfplumber.open(pdf_file) as pdf_document:
        return '\n'.join(page.extract_text() or '' for page in pdf_document.pages)


def extract_field(pattern, content):
    match = re.search(pattern, content) if pattern else None
    if not match:
        return ''
    return (match.group(1) if match.groups() else match.group(0)).strip()


def extract_fields(patterns, text, file_name):
    """Aplica cada expressão do modelo ao texto do PDF ou ao nome do arquivo, conforme a origem do campo."""
    return {
        row.field_name: extract_field(row.regex_pattern, file_name if getattr(row, SOURCE_COLUMN) == SOURCE_FILE else text)
        for row in patterns.itertuples(index=False)
    }


def detect_model(layout_models, text, file_name, utility):
    """Escolhe o modelo do layout que extrai mais campos obrigatórios e, no desempate, mais campos do texto do PDF.

    O identificador conta como extraído se qualquer um dos campos de identificação (ex.: RGI ou fornecimento) foi lido.
    """
    required = set(required_invoice_fields(utility))
    id_fields = set(identifier_fields(utility))

    def score(item):
        _, (patterns, fields) = item
        from_text = set(patterns.loc[patterns[SOURCE_COLUMN] == SOURCE_TEXT, 'field_name'])
        filled = {name for name, value in fields.items() if value}
        if filled & id_fields:
            filled.add(identifier_column(utility))
        return len(filled & required), len(filled & from_text)

    candidates = {
        model: (patterns, extract_fields(patterns, text, file_name))
        for model, patterns in layout_models.items()
    }
    model, (_, fields) = max(candidates.items(), key=score)
    return model, fields


# Tabelas

def _clean(dataframe, columns):
    dataframe = dataframe.copy()
    dataframe.columns = dataframe.columns.astype(str).str.strip().str.lower()
    for column in columns:
        if column not in dataframe.columns:
            dataframe[column] = ''
    dataframe = dataframe[columns].fillna('').astype(str)
    for column in columns:
        dataframe[column] = dataframe[column].str.strip()
    non_empty_rows = (dataframe != '').any(axis=1)
    return dataframe[non_empty_rows].reset_index(drop=True)


def _normalize(table, dataframe):
    if table == IDENTIFIERS:
        for column in FLAG_COLUMNS:
            dataframe[column] = dataframe[column].str.upper().replace(FLAG_ALIASES)
    if table == MODELS:
        dataframe[SOURCE_COLUMN] = dataframe[SOURCE_COLUMN].str.lower().replace('', SOURCE_TEXT)
    return dataframe


def load_table(table, utility, model=None):
    path = resolve_path(table, utility, model)
    columns = table_columns(table, utility)
    if os.path.exists(path):
        dataframe = pd.read_csv(path, dtype=str, keep_default_na=False)
    else:
        dataframe = pd.DataFrame(columns=columns)
    return _normalize(table, _clean(dataframe, columns))


def prepare_for_save(table, dataframe, utility):
    return _normalize(table, _clean(dataframe, table_columns(table, utility)))


def validate_table(table, dataframe, utility):
    errors = []
    warnings = []
    columns = table_columns(table, utility)
    key = table_key(table, utility)
    optional = TABLES[table].get('optional', [])

    for column in columns:
        empty_rows = dataframe.index[dataframe[column] == ''].tolist()
        if empty_rows and column not in optional:
            errors.append(f'Preencha a coluna "{column_label(column)}" (linha {_rows(empty_rows)}).')

    duplicated = dataframe[dataframe.duplicated(subset=key, keep=False) & (dataframe[key] != '').all(axis=1)]
    if not duplicated.empty:
        values = sorted({' / '.join(row) for row in duplicated[key].itertuples(index=False)})
        errors.append(f'Registros repetidos: {", ".join(values)}.')

    if table == IDENTIFIERS:
        for column in identifier_fields(utility):
            normalized = dataframe[column].map(normalize_identifier)
            invalid = dataframe.index[(dataframe[column] != '') & ~normalized.str.fullmatch(r'\d+')].tolist()
            if invalid:
                warnings.append(f'{column_label(column)} com caracteres que não são números (linha {_rows(invalid)}).')

        supply = supply_column(utility)
        if supply:
            errors.extend(_identifier_conflicts(dataframe, identifier_column(utility), supply))

        for column in FLAG_COLUMNS:
            errors.extend(_invalid_options(dataframe, column, FLAG_OPTIONS))

        fichas = load_table(FICHAS, utility)
        known_pairs = set(zip(fichas['ficha'], fichas['acao']))
        missing = sorted({f'{f} ({a})' for f, a in zip(dataframe['ficha'], dataframe['acao']) if f and a and (f, a) not in known_pairs})
        if missing:
            warnings.append(f'Ficha/ação que não está em Fichas e ficará fora do relatório: {", ".join(missing)}.')

    if table == FICHAS:
        missing = sorted({f for f, d in zip(dataframe['ficha'], dataframe['dotacao']) if f and not d})
        if missing:
            warnings.append(f'Fichas sem dotação, que ficarão fora do relatório: {", ".join(missing)}.')

    return errors, warnings


def save_table(table, dataframe, utility, model=None):
    path = resolve_path(table, utility, model)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary_path = f'{path}.tmp'
    dataframe.to_csv(temporary_path, index=False, encoding='utf-8', lineterminator='\n')
    os.replace(temporary_path, path)


def _identifier_conflicts(dataframe, id_column, supply):
    """O fornecimento só serve de alternativa se apontar para um único registro, sem colidir com o RGI de outro."""
    errors = []
    supplies = dataframe[supply].map(normalize_identifier)
    filled = supplies != ''

    repeated = sorted(set(dataframe.loc[filled & supplies.duplicated(keep=False), supply]))
    if repeated:
        errors.append(f'{column_label(supply)} repetido: {", ".join(repeated)}.')

    ids = dataframe[id_column].map(normalize_identifier)
    clashes = [
        index for index in dataframe.index[filled]
        if (ids[ids.index != index] == supplies[index]).any()
    ]
    if clashes:
        errors.append(f'{column_label(supply)} igual ao {column_label(id_column)} de outro registro (linha {_rows(clashes)}).')
    return errors


def _invalid_options(dataframe, column, options):
    invalid = dataframe.index[(dataframe[column] != '') & ~dataframe[column].isin(options)].tolist()
    if not invalid:
        return []
    return [f'A coluna "{column_label(column)}" aceita apenas {" ou ".join(options)} (linha {_rows(invalid)}).']


def _rows(indexes):
    return ', '.join(str(i + 1) for i in indexes)
