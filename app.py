import streamlit as st

from pages.home import home
from pages.gerenciar_planilhas import gerenciar_planilhas

st.set_page_config(page_title='Faturas', page_icon=':material/receipt_long:', layout='centered')

nav = st.navigation([
    st.Page(home, title='Processar faturas', icon=':material/receipt_long:', default=True),
    st.Page(gerenciar_planilhas, title='Planilhas', icon=':material/table_edit:'),
])

nav.run()
