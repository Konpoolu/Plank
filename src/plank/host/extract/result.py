"""Checks that Inventor read the right files, and builds extraction.json from what it read."""

from plank.host.extract import EXTRACTOR_VERSION
from plank.host.extract.errors import JobFailed
from plank.host.extract.workspace import used_files
from plank.shared.convention import check_convention
from plank.shared.extraction import CadReading, Extraction, Violation
from plank.shared.gears import check_ratios, work_out_drives
from plank.shared.jobs import Job, JobFiles
from plank.shared.paths import same_file_key


def check_files(reading: CadReading, files: JobFiles, job: Job) -> CadReading:
    """Inventor can load another file with the same name without an error, so compare every file it used.

    Returns the same reading with the paths spelled as they were pushed, as Windows ignores capitals and the
    rest of Plank does not.
    """
    pushed = {}
    for released in [files.design, *files.libraries]:
        folder = released.manifest.folder
        for file in used_files(released.manifest, job.convention).values():
            path = f"{folder}/{file.path}"
            pushed[same_file_key(path)] = (path, file.sha256)

    documents, keys = [], {}
    for document in reading.documents:
        path, sha256 = pushed.get(same_file_key(document.path), (None, None))
        if path is None:
            raise JobFailed(
                f"Inventor loaded '{document.path}', which is not part of this version or its libraries."
                " Its values would belong to another part, so nothing was read. Is a file with that name in"
                " another folder?"
            )
        if document.sha256 != sha256:
            raise JobFailed(
                f"Inventor read '{path}' with other contents than were pushed, so nothing was kept. Another"
                " program may have changed it on the Windows host."
            )
        renamed = document.model_copy(update={"path": path})
        documents.append(renamed)
        keys[document.key] = renamed.key

    top = keys[reading.top_assembly]
    design = files.design.manifest
    if next(d.path for d in documents if d.key == top) != f"{design.folder}/{design.top_assembly}":
        raise JobFailed(f"Inventor opened '{top}' instead of the top assembly '{design.top_assembly}'.")
    occurrences = [
        o.model_copy(update={"document": keys[o.document]}) if isinstance(o.document, str) else o
        for o in reading.occurrences
    ]
    return CadReading(
        top_assembly=top, documents=documents, occurrences=occurrences, missing_files=reading.missing_files
    )


def broken_features(reading: CadReading, broken: dict[str, int]) -> list[Violation]:
    """Inventor gives a part's mass without a word when one of its features failed. The message does not name
    the features: designers type those names, and redaction does not know them."""
    pushed = {same_file_key(document.path): document.path for document in reading.documents}
    return [
        Violation(
            rule="broken-feature",
            file=pushed.get(same_file_key(path), path),
            message=f"Inventor cannot compute {count} {'feature' if count == 1 else 'features'} of this part,"
            " so its shape and mass are not as designed. Its model tree in Inventor marks them",
        )
        for path, count in broken.items()
    ]


def build_extraction(
    reading: CadReading, files: JobFiles, job: Job, build: str | None, broken: dict[str, int] | None = None
) -> Extraction:
    drives = work_out_drives(reading, job.convention, job.gear_words)
    violations = check_convention(reading, job.convention)
    violations += check_ratios(reading, drives, job.convention, job.gear_words)
    violations += broken_features(reading, broken or {})
    return Extraction(
        **{name: getattr(reading, name) for name in CadReading.model_fields},
        project=job.project,
        version=job.version,
        manifest_sha256=files.design.manifest.sha256(),
        extractor_version=EXTRACTOR_VERSION,
        inventor_build=build or "unknown",
        drives=drives,
        violations=sorted(violations, key=lambda v: (v.rule, v.file or "", v.message)),
    )
