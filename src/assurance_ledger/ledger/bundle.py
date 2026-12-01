"""Self-contained event/snapshot export. Domain events explicitly list snapshot_refs."""
import json
import os
import tempfile
from pathlib import Path
from .checkpoint import sign_checkpoint,verify_signed_export
from .independent_verify import VerificationError, _object
from .canonical import canonical_bytes
from .snapshots import SnapshotStore
from .snapshot_references import snapshot_references

def export_bundle(events, destination, private_key, *, snapshots_root=None):
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():raise FileExistsError(destination)
    # Build privately, publish only after all referenced snapshots are captured.
    import shutil
    stage=Path(tempfile.mkdtemp(prefix='.bundle-',dir=destination.parent))
    try:
        metadata=events.export_jsonl(stage/'events.jsonl')
        refs=set()
        for line in (stage/'events.jsonl').read_text(encoding='utf-8').splitlines():
            body=json.loads(line)['body']
            refs.update(snapshot_references(body))
        snapshots=SnapshotStore(events, directory=snapshots_root, initialize=False);(stage/'snapshots').mkdir()
        for ref in refs:
            if len(ref)!=71 or not ref.startswith('sha256:') or any(c not in '0123456789abcdef' for c in ref[7:]):raise ValueError('invalid snapshot address')
            (stage/'snapshots'/f'{ref[7:]}.json').write_bytes(canonical_bytes(snapshots.read(ref)))
        checkpoint=sign_checkpoint(metadata['count'],metadata['head'],private_key)
        (stage/'checkpoint.json').write_bytes(canonical_bytes(checkpoint))
        # No merging into existing folders; same-filesystem publication.
        os.rename(stage,destination)
    except BaseException:
        shutil.rmtree(stage);raise
    return metadata

def verify_bundle(directory, public_key, *, trusted_checkpoint=None):
    """Independent event verification plus direct snapshot hashing, no DB required."""
    import hashlib
    import rfc8785
    directory=Path(directory)
    checkpoint=json.loads((directory/'checkpoint.json').read_text(encoding='utf-8'),object_pairs_hook=_object)
    if trusted_checkpoint is not None:
        retained = json.loads(Path(trusted_checkpoint).read_text(encoding="utf-8"), object_pairs_hook=_object)
        if retained != checkpoint:
            raise VerificationError("independent checkpoint does not match bundle")
    metadata=verify_signed_export(directory/'events.jsonl',checkpoint,public_key)
    refs=set()
    for line in (directory/'events.jsonl').read_text(encoding='utf-8').splitlines():
        try:
            refs.update(snapshot_references(json.loads(line, object_pairs_hook=_object)["body"]))
        except ValueError as error:
            raise VerificationError(str(error)) from error
    for ref in refs:
        if len(ref)!=71 or not ref.startswith('sha256:') or any(c not in '0123456789abcdef' for c in ref[7:]):raise VerificationError('invalid snapshot address')
        path=directory/'snapshots'/f'{ref[7:]}.json'
        if not path.is_file():raise VerificationError('snapshot missing')
        value=json.loads(path.read_text(encoding='utf-8'),object_pairs_hook=_object)
        actual='sha256:'+hashlib.sha256(rfc8785.dumps(value)).hexdigest()
        if actual!=ref:raise VerificationError('snapshot hash mismatch')
    return dict(metadata,snapshots=len(refs))
