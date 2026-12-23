"""The text of the documents that designers keep beside their CAD, such as notes and CSV files.

- `folder.py`: which files of a version are documents, and their text, kept after the first time it was read
- `child.py`: the other process that reads a document, with limits, because a document is an untrusted file
- `readers.py`: one function for each type of file
"""

from plank.server.documents.folder import Document, DocumentFolder, Line, Unreadable

__all__ = ["Document", "DocumentFolder", "Line", "Unreadable"]
