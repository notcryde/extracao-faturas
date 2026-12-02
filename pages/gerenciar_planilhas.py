import streamlit as st
from core.data_manager import (
    EDITABLE_TABLES,
    FLAG_COLUMNS,
    FLAG_OPTIONS,
    TABLES,
    UTILITIES,
    load_table,
    prepare_for_save,
    resolve_path,
    save_table,
    table_key,
    validate_table,
)
from core.labels import column_label


def gerenciar_planilhas():
    st.session_state.setdefault('editor_versions', {})

    if 'flash' in st.session_state:
        st.toast(st.session_state.pop('flash'))

    st.title('Planilhas')
    st.caption('Cadastros usados para identificar as faturas e montar o relatório.')

    for warning in st.session_state.pop('save_warnings', []):
        st.warning(warning)

    selector_columns = st.columns(2)
    tabela = selector_columns[0].selectbox('Planilha', options=EDITABLE_TABLES, format_func=lambda table: TABLES[table]['label'])
    concessionaria = selector_columns[1].selectbox('Concessionária', options=UTILITIES)
    st.caption(TABLES[tabela]['description'] + ' Edite direto na tabela; as mudanças só valem depois de **Salvar**.')

    path = resolve_path(tabela, concessionaria)
    version = st.session_state.editor_versions.get(path, 0)

    original = load_table(tabela, concessionaria)
    key_columns = table_key(tabela, concessionaria)

    edited = st.data_editor(
        data=original,
        num_rows='dynamic',
        hide_index=True,
        width='stretch',
        column_config={column: _column_config(column, key_columns) for column in original.columns},
        key=f'editor_{path}_{version}',
    )

    cleaned = prepare_for_save(tabela, edited, concessionaria)
    has_changes = not cleaned.equals(original)

    save_column, discard_column, status_column = st.columns([1, 1, 4], vertical_alignment='center')
    save_clicked = save_column.button('Salvar', type='primary', width='stretch', disabled=not has_changes)
    discard_clicked = discard_column.button('Descartar', width='stretch', disabled=not has_changes)
    status_column.caption(f'{len(cleaned)} linhas' + (' · alterações não salvas' if has_changes else ''))

    if discard_clicked:
        st.session_state.editor_versions[path] = version + 1
        st.rerun()

    if save_clicked:
        errors, warnings = validate_table(tabela, cleaned, concessionaria)
        if errors:
            st.error('Não foi possível salvar:\n\n' + '\n'.join(f'- {error}' for error in errors))
        else:
            try:
                save_table(tabela, cleaned, concessionaria)
            except Exception as error:
                st.error(f'Erro ao salvar: {error}')
            else:
                st.session_state.flash = 'Planilha salva.'
                st.session_state.save_warnings = warnings
                st.session_state.editor_versions[path] = version + 1
                st.rerun()


def _column_config(column, key_columns):
    label = column_label(column)
    if column in FLAG_COLUMNS:
        return st.column_config.SelectboxColumn(label=label, options=FLAG_OPTIONS, required=True)
    return st.column_config.TextColumn(label=label, required=column in key_columns)
