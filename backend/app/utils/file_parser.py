"""
File Parser Utility
Supports text extraction from PDF, Markdown, TXT files
"""

from pathlib import Path
from typing import List

from .logger import get_logger

logger = get_logger("crowdlens.file_parser")


class FileParser:
    """File Parser"""

    SUPPORTED_EXTENSIONS = {'.pdf', '.md', '.markdown', '.txt'}

    @classmethod
    def extract_text(cls, file_path: str) -> str:
        """
        Extract text from file

        Args:
            file_path: File path

        Returns:
            Extracted text content
        """
        from .ingestion import run_ingestion
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError('Source file does not exist.')
        if path.suffix.lower() not in cls.SUPPORTED_EXTENSIONS:
            raise ValueError('Unsupported file format.')
        return run_ingestion('file', str(path.resolve()) if not path.is_symlink() else str(path))

    @classmethod
    def extract_from_multiple(cls, file_paths: List[str]) -> str:
        """
        Extract text from multiple files and merge

        Args:
            file_paths: List of file paths

        Returns:
            Merged text
        """
        all_texts = []

        for i, file_path in enumerate(file_paths, 1):
            try:
                text = cls.extract_text(file_path)
                filename = Path(file_path).name
                all_texts.append(f"=== Document {i}: {filename} ===\n{text}")
            except Exception as e:
                logger.warning("Failed to extract text from document %s: %s", file_path, e)
                all_texts.append(f"=== Document {i}: {file_path} (extraction failed: {str(e)}) ===")

        return "\n\n".join(all_texts)


def split_text_into_chunks(
    text: str,
    chunk_size: int = 3000,
    overlap: int = 200
) -> List[str]:
    """
    Split text into chunks

    Args:
        text: Original text
        chunk_size: Characters per chunk
        overlap: Overlapping characters

    Returns:
        List of text chunks
    """
    if len(text) <= chunk_size:
        return [text] if text.strip() else []

    chunks = []
    start = 0

    while start < len(text):
        end = start + chunk_size

        # Try to split at sentence boundaries
        if end < len(text):
            # Find nearest sentence ending
            for sep in ['。', '！', '？', '.\n', '!\n', '?\n', '\n\n', '. ', '! ', '? ']:
                last_sep = text[start:end].rfind(sep)
                if last_sep != -1 and last_sep > chunk_size * 0.3:
                    end = start + last_sep + len(sep)
                    break

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        # Next chunk starts at overlap position
        next_start = end - overlap if end < len(text) else len(text)
        # A chunk no longer than the overlap would not advance; skip the overlap then.
        start = next_start if next_start > start else end

    return chunks

