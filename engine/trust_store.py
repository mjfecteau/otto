"""Use a bundled Mozilla CA set only when Python has no configured trust store.

This changes only the running application's environment, keeps verification on,
and respects explicit operator SSL_CERT_FILE/SSL_CERT_DIR configuration.
"""
import os
import ssl
from pathlib import Path

def configure():
    if os.environ.get('SSL_CERT_FILE') or os.environ.get('SSL_CERT_DIR'):
        return 'operator-configured'
    paths=ssl.get_default_verify_paths()
    if paths.cafile or paths.capath:
        return 'system'
    try:
        import certifi
        certificate=Path(certifi.where())
    except ImportError:
        return 'unavailable'
    if not certificate.is_file():return 'unavailable'
    os.environ['SSL_CERT_FILE']=str(certificate)
    return 'bundled-mozilla'
