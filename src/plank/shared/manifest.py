"""The manifest: exactly which files make up one version of a project or parts library."""

import hashlib
from collections import Counter
from typing import Annotated, Literal

from pydantic import Field, model_validator

from plank.shared.paths import FolderName, RelativePath, same_file_key
from plank.shared.schema import Many, ProjectId, Schema, Sha256, VersionId, canonical_json


class ManifestFile(Schema):
    path: RelativePath  # inside the project folder
    size: Annotated[int, Field(ge=0)]
    sha256: Sha256


class LibraryVersion(Schema):
    """A parts library this version was built against. The library is a Plank project itself."""

    project: ProjectId
    version: VersionId


class Manifest(Schema):
    """Written by the client before a push.

    It has no version number, because the server gives one when it releases the push. Who pushed, and
    when, are in the server's release record.
    """

    schema_version: Literal[1] = 1
    project: ProjectId
    folder: FolderName  # the project's folder in the workspace, beside the libraries
    base_version: VersionId | None  # the version this one was made from; None for a first push
    top_assembly: RelativePath | None  # None for a parts library
    libraries: Many[LibraryVersion] = []
    files: Many[ManifestFile]

    @model_validator(mode="after")
    def _check(self):
        times = Counter(same_file_key(f.path) for f in self.files)
        if len(times) != len(self.files):
            repeated = sorted({f.path for f in self.files if times[same_file_key(f.path)] > 1})
            raise ValueError(f"the same path is listed twice: {', '.join(repeated)}")
        if self.top_assembly is not None and self.top_assembly not in {f.path for f in self.files}:
            raise ValueError(f"top assembly '{self.top_assembly}' is not in the list of files")
        names = [library.project for library in self.libraries]
        if len(names) != len(set(names)):
            raise ValueError("a library is listed twice")
        # Sorted, so that the same files always give the same hash
        self.files.sort(key=lambda f: f.path)
        self.libraries.sort(key=lambda library: library.project)
        return self

    def sha256(self) -> str:
        """Identifies this exact manifest. Shown in CAD.md."""
        return hashlib.sha256(canonical_json(self).encode()).hexdigest()
