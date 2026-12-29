"""
File parsers for different document types
"""

import os
from typing import List, Dict
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
from PyPDF2 import PdfReader
from langchain_text_splitters import RecursiveCharacterTextSplitter
import xlrd

class FileParser:
    """Handles parsing of various file formats"""
    
    def __init__(self):
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=500,
            chunk_overlap=50,
            length_function=len
        )
    
    def parse_pdf(self, file_path: str) -> List[str]:
        """Parse PDF files"""
        try:
            reader = PdfReader(file_path)
            texts = [page.extract_text() or "" for page in reader.pages]
            return self._split_texts(texts)
        except Exception as e:
            print(f"Error parsing PDF {file_path}: {e}")
            return []
    
    def parse_excel(self, file_path: str) -> List[str]:
        """Parse Excel files"""
        try:
            if file_path.lower().endswith('.xlsx'):
                workbook = load_workbook(file_path, read_only=True, data_only=True)
                texts = [
                    "\n".join(
                        "\t".join("" if value is None else str(value) for value in row)
                        for row in worksheet.iter_rows(values_only=True)
                    )
                    for worksheet in workbook.worksheets
                ]
                workbook.close()
            else:
                workbook = xlrd.open_workbook(file_path)
                texts = [
                    "\n".join(
                        "\t".join(str(value) for value in worksheet.row_values(row))
                        for row in range(worksheet.nrows)
                    )
                    for worksheet in workbook.sheets()
                ]
            return self._split_texts(texts)
        except Exception as e:
            print(f"Error parsing Excel {file_path}: {e}")
            return []
    
    def parse_docx(self, file_path: str) -> List[str]:
        """Parse Word documents"""
        try:
            document = Document(file_path)
            texts = [paragraph.text for paragraph in document.paragraphs]
            texts.extend(
                "\t".join(cell.text for cell in row.cells)
                for table in document.tables
                for row in table.rows
            )
            return self._split_texts(texts)
        except Exception as e:
            print(f"Error parsing DOCX {file_path}: {e}")
            return []
    
    def parse_ppt(self, file_path: str) -> List[str]:
        """Parse PowerPoint files"""
        try:
            presentation = Presentation(file_path)
            texts = []
            for slide in presentation.slides:
                for shape in slide.shapes:
                    if getattr(shape, "has_text_frame", False):
                        texts.append("\n".join(
                            paragraph.text for paragraph in shape.text_frame.paragraphs
                        ))
                    if getattr(shape, "has_table", False):
                        texts.extend(
                            "\t".join(cell.text for cell in row.cells)
                            for row in shape.table.rows
                        )
            return self._split_texts(texts)
        except Exception as e:
            print(f"Error parsing PPT {file_path}: {e}")
            return []
    
    def parse_text(self, file_path: str) -> List[str]:
        """Parse plain text files"""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            texts = [content]
            return self._split_texts(texts)
        except Exception as e:
            print(f"Error parsing text {file_path}: {e}")
        return []
    
    def _split_texts(self, texts: List[str]) -> List[str]:
        """Split texts into chunks"""
        all_chunks = []
        for text in texts:
            chunks = self.text_splitter.split_text(text)
            all_chunks.extend(chunks)
        return all_chunks
    
    def parse_file(self, file_path: str) -> List[str]:
        """Auto-detect and parse file based on extension"""
        ext = os.path.splitext(file_path)[1].lower()
        
        parsers = {
            '.pdf': self.parse_pdf,
            '.xlsx': self.parse_excel,
            '.xls': self.parse_excel,
            '.docx': self.parse_docx,
            '.pptx': self.parse_ppt,
            '.ppt': self.parse_ppt,
            '.txt': self.parse_text,
        }
        
        parser = parsers.get(ext)
        if parser:
            return parser(file_path)
        else:
            raise ValueError(f"Unsupported file format: {ext}")
