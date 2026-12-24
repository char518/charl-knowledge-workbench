from dataclasses import dataclass, field
from typing import Optional


@dataclass
class RemoteSpace:
    space_id: str
    name: str
    description: str = ""
    url: str = ""


@dataclass
class RemoteDocMeta:
    external_id: str
    title: str
    url: str
    updated_at: str = ""
    version: str = ""
    parent_path: str = ""
    doc_type: str = "doc"
    space_id: str = ""


@dataclass
class RemoteDocument:
    meta: RemoteDocMeta
    markdown: str
    raw_bytes: Optional[bytes] = None
    raw_ext: str = "md"
    images: list = field(default_factory=list)


class BaseConnector:
    provider = "base"

    def __init__(self, credentials: dict, config: Optional[dict] = None):
        self.credentials = credentials or {}
        self.config = config or {}

    def test_connection(self) -> dict:
        raise NotImplementedError

    def list_spaces(self) -> list[RemoteSpace]:
        raise NotImplementedError

    def list_documents(self, space_id: str, config: Optional[dict] = None) -> list[RemoteDocMeta]:
        raise NotImplementedError

    def fetch_document(self, external_id: str, meta: Optional[RemoteDocMeta] = None) -> RemoteDocument:
        raise NotImplementedError

    def parse_url(self, url: str):
        return None
