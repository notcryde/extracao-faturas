"""Nomes exibidos ao usuário para as colunas internas (que seguem a convenção snake_case, sem acento)."""

COLUMN_LABELS = {
    # Cadastros
    'ficha': 'Ficha',
    'dotacao': 'Dotação',
    'acao': 'Ação',
    'secretaria': 'Secretaria',
    'empenho': 'Empenho',
    'af': 'AF',
    'uc': 'UC',
    'rgi': 'RGI',
    'fornecimento': 'Fornecimento',
    'eh_centro_comunitario': 'É centro comunitário?',
    'debito_automatico': 'Débito automático?',
    # Campos extraídos das faturas
    'num_fatura': 'Nº Fatura',
    'medidor': 'Medidor',
    'hidrometro': 'Hidrômetro',
    'valor': 'Valor',
    'consumo': 'Consumo',
    'vencimento': 'Vencimento',
    'retencao': 'Retenção',
    'modelo': 'Modelo',
    # Conferência do lote
    'arquivo': 'Arquivo',
    'identificador': 'Identificador',
    'motivo': 'Motivo',
    'observacao': 'Observação',
}

MODEL_LABELS = {
    'padrao': 'Padrão',
    'antiga': 'Antiga',
    'grupo_1': 'Grupo 1',
    'grupo_2': 'Grupo 2',
}


def column_label(column):
    return COLUMN_LABELS.get(column, column.replace('_', ' ').capitalize())


def model_label(model):
    return MODEL_LABELS.get(model, model.replace('_', ' ').capitalize())


def with_labels(dataframe):
    """Cópia do dataframe com os nomes de coluna e de modelo prontos para exibição/exportação."""
    labeled = dataframe.copy()
    if 'modelo' in labeled.columns:
        labeled['modelo'] = labeled['modelo'].map(model_label)
    return labeled.rename(columns=column_label)
