import io
import zipfile

from core.csv_processor import FILE_COLUMN
from core.data_manager import identifier_column, load_identifiers, normalize_identifier


def generate_zip(invoices_dataframe, invoice_files, utility_company, location):
    """Organiza os PDFs das faturas já processadas em pastas "ficha (ação)".

    Usa o resultado de process_csv em vez de reler os PDFs: o ZIP fica sempre igual ao
    relatório (mesmas faturas, mesma classificação) e o processamento não é feito duas vezes.
    """
    try:
        id_column = identifier_column(utility_company)
        identifiers_dataframe = load_identifiers(utility_company, location)
        identifier_to_folder_map = {
            normalize_identifier(record[id_column]): f"{record['ficha']} ({record['acao']})"
            for _, record in identifiers_dataframe.iterrows()
        }
        files_by_name = {invoice_file.name: invoice_file for invoice_file in invoice_files}

        memory_buffer = io.BytesIO()
        with zipfile.ZipFile(memory_buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for _, invoice in invoices_dataframe.iterrows():
                folder = identifier_to_folder_map[invoice[id_column]]
                invoice_file = files_by_name[invoice[FILE_COLUMN]]
                invoice_file.seek(0)
                archive.writestr(f'{folder}/{invoice_file.name}', invoice_file.read())

        return memory_buffer.getvalue()

    except Exception as application_error:
        raise Exception(f'Ocorreu um erro durante a geração do arquivo ZIP: {str(application_error)}')
