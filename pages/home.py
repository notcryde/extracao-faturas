import re
import unicodedata
from dataclasses import dataclass
from datetime import date

import streamlit as st

from core.csv_processor import EXPECTED_REASONS, REASON_OTHER_DEBIT, REASON_OTHER_LOCATION, ProcessingResult, process_csv, spreadsheet_dataframe
from core.data_manager import DEBIT_TYPES, LOCATIONS, UTILITIES, layout_models, list_layouts, parse_currency
from core.labels import model_label, with_labels
from core.report_processor import generate_report
from core.zip_processor import generate_zip

OUTPUT_SPREADSHEET = 'Planilha'
OUTPUT_REPORT = 'Relatório'
OUTPUT_DESCRIPTIONS = {
    OUTPUT_SPREADSHEET: 'Tabela com os dados extraídos de cada fatura do local, de qualquer tipo de débito.',
    OUTPUT_REPORT: 'Relatório de pagamento em Excel, agrupado por dotação/ação, de um tipo de débito.',
}
MONTHS = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
          'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']

RESULT_STATE_KEY = 'processing_output'
XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


@dataclass(frozen=True)
class Request:
    """Tudo o que define um processamento. Se qualquer item muda, o resultado anterior deixa de valer."""
    concessionaria: str
    layout: str
    local: str
    competencia: str
    saida: str
    tipo_debito: str | None
    conta: str
    gerar_zip: bool
    arquivos: tuple

    @property
    def is_report(self):
        return self.saida == OUTPUT_REPORT

    def file_name(self, prefix, extension):
        parts = [prefix, self.concessionaria, self.local, self.competencia.replace('/', '-')]
        if self.is_report:
            parts.append(f'Debito {self.tipo_debito}')
        return f'{_slug("_".join(parts))}.{extension}'


@dataclass
class Output:
    request: Request
    result: ProcessingResult
    spreadsheet: bytes | None = None
    report: bytes | None = None
    zip: bytes | None = None


def home():
    st.title('Processar faturas')
    st.caption('Envie as faturas em PDF, escolha o que gerar e confira o resultado antes de baixar.')

    faturas, concessionaria, layout = _invoices_section()
    if not layout:
        st.warning(f'A {concessionaria} não tem nenhum layout de fatura configurado (data/layouts).')
        return

    request = _options_section(concessionaria, layout, faturas)
    pending = _missing_inputs(request)

    if st.button('Processar', type='primary', width='stretch', disabled=bool(pending)):
        _run(request, faturas)
    if pending:
        st.caption('Para processar, ' + ' e '.join(pending) + '.')

    output = st.session_state.get(RESULT_STATE_KEY)
    if output is None:
        return
    if output.request != request:
        st.info('As faturas ou as opções mudaram desde o último processamento. Clique em **Processar** para atualizar o resultado.')
        return
    _show_output(output)


# Entradas

def _invoices_section():
    with st.container(border=True):
        st.subheader('1. Faturas')
        left, right = st.columns(2)
        concessionaria = left.selectbox('Concessionária', options=UTILITIES)
        layouts = list_layouts(concessionaria)
        layout = right.selectbox(
            'Layout da fatura',
            options=layouts,
            help=_layout_help(concessionaria, layouts),
        )
        faturas = st.file_uploader('Faturas em PDF', type=['pdf'], accept_multiple_files=True)
        if faturas:
            st.caption(f'{len(faturas)} arquivo(s) selecionado(s).')
    return faturas, concessionaria, layout


def _layout_help(concessionaria, layouts):
    lines = []
    for layout in layouts:
        models = layout_models(concessionaria, layout)
        if len(models) > 1:
            lines.append(f'**{layout}**: reconhece automaticamente {" e ".join(model_label(m) for m in models)}; podem vir no mesmo lote.')
        else:
            lines.append(f'**{layout}**: modelo {model_label(models[0])}.')
    return '\n\n'.join(lines)


def _options_section(concessionaria, layout, faturas):
    with st.container(border=True):
        st.subheader('2. O que gerar')
        local_column, month_column, year_column = st.columns([2, 1, 1])
        local = local_column.selectbox('Local', options=LOCATIONS)
        competencia = _competencia_input(month_column, year_column)

        saida = st.segmented_control('Saída', options=[OUTPUT_SPREADSHEET, OUTPUT_REPORT], default=OUTPUT_SPREADSHEET, required=True)
        st.caption(OUTPUT_DESCRIPTIONS[saida])

        tipo_debito, conta, gerar_zip = None, '', False
        if saida == OUTPUT_REPORT:
            debit_column, account_column = st.columns(2)
            tipo_debito = debit_column.segmented_control('Tipo de débito', options=DEBIT_TYPES, default=DEBIT_TYPES[0], required=True)
            conta = account_column.text_input('Conta bancária', placeholder='Ex.: 12345-6').strip()
            gerar_zip = st.toggle('Gerar também um ZIP com os PDFs separados por ficha', value=True)

    return Request(
        concessionaria=concessionaria,
        layout=layout,
        local=local,
        competencia=competencia,
        saida=saida,
        tipo_debito=tipo_debito,
        conta=conta,
        gerar_zip=gerar_zip,
        arquivos=tuple(f.file_id for f in faturas or []),
    )


def _competencia_input(month_column, year_column):
    """Mês/ano por seleção (não texto livre), já sugerindo o mês anterior, que é o caso mais comum."""
    today = date.today()
    default_month, default_year = (today.month - 1, today.year) if today.month > 1 else (12, today.year - 1)
    month = month_column.selectbox('Mês de competência', options=range(1, 13), index=default_month - 1, format_func=lambda m: MONTHS[m - 1])
    year = year_column.number_input('Ano', min_value=2020, max_value=today.year + 1, value=default_year, step=1)
    return f'{month:02d}/{year}'


def _missing_inputs(request):
    missing = []
    if not request.arquivos:
        missing.append('envie ao menos uma fatura')
    if request.is_report and not request.conta:
        missing.append('informe a conta bancária')
    return missing


# Processamento

def _run(request, faturas):
    st.session_state.pop(RESULT_STATE_KEY, None)
    try:
        with st.spinner(f'Lendo {len(faturas)} fatura(s)...'):
            st.session_state[RESULT_STATE_KEY] = _process(request, faturas)
    except Exception as error:
        st.error(str(error))


def _process(request, faturas):
    result = process_csv(
        invoices=faturas,
        utility_company=request.concessionaria,
        location=request.local,
        layout=request.layout,
        tipo_debito=request.tipo_debito,
    )
    output = Output(request=request, result=result)
    if result.invoices.empty:
        return output

    if request.is_report:
        output.report = generate_report(
            processed_dataframe=result.invoices,
            utility_company=request.concessionaria,
            location=request.local,
            mes_competencia=request.competencia,
            tipo_debito=request.tipo_debito,
            conta=request.conta,
        )
        if request.gerar_zip:
            output.zip = generate_zip(result.invoices, faturas, request.concessionaria, request.local)
    else:
        # utf-8-sig: o Excel só reconhece os acentos dos cabeçalhos com o BOM.
        output.spreadsheet = spreadsheet_dataframe(result.invoices, request.concessionaria).to_csv(index=False).encode('utf-8-sig')
    return output


# Resultado

def _show_output(output):
    result, request = output.result, output.request
    expected = result.discarded['motivo'].isin(EXPECTED_REASONS)
    problems, others = result.discarded[~expected], result.discarded[expected]
    total_value = result.invoices['valor'].map(parse_currency).sum() if not result.invoices.empty else 0.0

    with st.container(border=True):
        st.subheader('3. Resultado')

        # O valor em reais é bem mais largo que as contagens; com colunas iguais ele é cortado ("R$ 15.0…").
        metric_columns = st.columns([1, 1, 3, 1])
        metric_columns[0].metric('Enviadas', len(request.arquivos))
        metric_columns[1].metric('Incluídas', len(result.invoices))
        metric_columns[2].metric('Valor total', _brl(total_value))
        metric_columns[3].metric('Pendências', len(problems) + len(result.missing))

        if not problems.empty or not result.missing.empty:
            st.error('Há pendências na conferência. Verifique antes de usar o resultado.', icon=':material/error:')
        elif result.invoices.empty:
            st.warning(_empty_selection_message(request, others), icon=':material/warning:')
        else:
            st.success('Conferência ok: todas as faturas foram reconhecidas e todos os identificadores cadastrados para esta seleção têm fatura.', icon=':material/check_circle:')

        if result.invoices.empty:
            if not problems.empty or not result.missing.empty:
                st.warning('Nenhuma fatura do lote corresponde aos identificadores desta seleção, então nenhum arquivo foi gerado.')
        else:
            _downloads(output)

        if not problems.empty:
            with st.expander(f'{len(problems)} PDF(s) não reconhecido(s)', expanded=True, icon=':material/description:'):
                st.dataframe(with_labels(problems), hide_index=True, width='stretch')
        if not result.missing.empty:
            with st.expander(f'{len(result.missing)} identificador(es) cadastrado(s) sem fatura no lote', expanded=True, icon=':material/search_off:'):
                st.dataframe(with_labels(result.missing), hide_index=True, width='stretch')
        if not result.notices.empty:
            with st.expander(f'{len(result.notices)} fatura(s) incluída(s) para conferir o identificador', icon=':material/info:'):
                st.caption('Estas faturas entraram no resultado, mas foram reconhecidas pelo fornecimento ou têm fornecimento diferente do cadastro.')
                st.dataframe(with_labels(result.notices), hide_index=True, width='stretch')
        if not others.empty:
            with st.expander(f'{len(others)} fatura(s) de outro local ou tipo de débito (não entram nesta seleção)', icon=':material/filter_alt:'):
                st.dataframe(with_labels(others), hide_index=True, width='stretch')
        if not result.invoices.empty:
            with st.expander(f'Faturas incluídas ({len(result.invoices)})', expanded=not request.is_report, icon=':material/table:'):
                # Na saída Planilha, mostra exatamente o que vai no CSV; no relatório, a extração completa (com o PDF de origem).
                table = with_labels(result.invoices) if request.is_report else spreadsheet_dataframe(result.invoices, request.concessionaria)
                st.dataframe(table, hide_index=True, width='stretch')


def _empty_selection_message(request, others):
    """Explica por que nada foi gerado quando todas as faturas são de outra seleção (local ou tipo de débito)."""
    selection = request.local + (f', débito {request.tipo_debito}' if request.is_report else '')
    counts = others['motivo'].value_counts()
    details = []
    if counts.get(REASON_OTHER_DEBIT):
        details.append(f'{counts[REASON_OTHER_DEBIT]} de outro tipo de débito')
    if counts.get(REASON_OTHER_LOCATION):
        details.append(f'{counts[REASON_OTHER_LOCATION]} de outro local')
    breakdown = f': {" e ".join(details)}' if details else ''
    return (f'Nenhuma fatura do lote é de {selection}{breakdown}. Nenhum arquivo foi gerado; '
            'confira se o local e o tipo de débito escolhidos estão certos.')


def _downloads(output):
    request = output.request
    files = []
    if output.spreadsheet is not None:
        files.append(('Baixar planilha (CSV)', output.spreadsheet, request.file_name('Faturas', 'csv'), 'text/csv', ':material/download:'))
    if output.report is not None:
        files.append(('Baixar relatório (Excel)', output.report, request.file_name('Relatorio', 'xlsx'), XLSX_MIME, ':material/download:'))
    if output.zip is not None:
        files.append(('Baixar PDFs por ficha (ZIP)', output.zip, request.file_name('Faturas', 'zip'), 'application/zip', ':material/folder_zip:'))

    for column, (label, data, file_name, mime, icon) in zip(st.columns(len(files)), files):
        # on_click='ignore': baixar não recarrega a página, então o resultado continua na tela.
        column.download_button(label, data=data, file_name=file_name, mime=mime, icon=icon,
                               type='primary', width='stretch', on_click='ignore')


def _brl(value):
    return 'R$ ' + f'{value:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _slug(text):
    ascii_text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Za-z0-9]+', '_', ascii_text).strip('_')
