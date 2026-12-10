"""Small, shared helpers for replacing files without truncating originals."""
import errno
import os
import stat
import tempfile


def atomic_write_bytes(path, data, mode=None):
    """Replace a file only after its complete contents have been flushed.

    Stage beside the destination so os.replace stays on one filesystem.
    Close the temporary file before replacing (required on Windows), and
    remove it on any failure. Follow existing symlinks, as open(path, 'w')
    did. Preserve existing permission bits unless an explicit mode is given;
    new files default to tempfile's private permissions.

    This protects against write/flush/replace failures, not concurrent edits
    or power loss after replacement (the parent directory is not fsynced).
    """
    path = os.path.realpath(path)
    existing_mode = None
    try:
        existing_mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        pass
    if existing_mode is not None and not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
    target_mode = mode if mode is not None else existing_mode
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="wb", dir=os.path.dirname(path), prefix=".otto-",
                suffix=".tmp", delete=False) as f:
            temporary = f.name
            f.write(data)
            f.flush()
            if target_mode is not None:
                os.chmod(temporary, target_mode)
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def atomic_write_text(path, text, mode=None):
    """Write UTF-8 with exactly the supplied line endings; return byte count.

    Encode before creating a temporary file or touching the destination,
    so even invalid Unicode (such as an unpaired surrogate) is harmless.
    """
    data = text.encode("utf-8")
    atomic_write_bytes(path, data, mode=mode)
    return len(data)
