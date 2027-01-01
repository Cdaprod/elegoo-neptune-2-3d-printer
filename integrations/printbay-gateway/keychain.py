"""Store only the scoped ingestion key in the user's macOS Keychain."""

import ctypes
import hmac
import subprocess

SERVICE = b"com.cdaprod.printbay-gateway.ingestion"
ACCOUNT = b"neptune"


def security():
    lib = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ptr, uint, char = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p
    lib.SecKeychainFindGenericPassword.argtypes = [
        ptr,
        uint,
        char,
        uint,
        char,
        ctypes.POINTER(uint),
        ctypes.POINTER(ptr),
        ptr,
    ]
    lib.SecKeychainAddGenericPassword.argtypes = [
        ptr,
        uint,
        char,
        uint,
        char,
        uint,
        char,
        ptr,
    ]
    lib.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    return lib


def get():
    lib = security()
    length, data = ctypes.c_uint32(), ctypes.c_void_p()
    status = lib.SecKeychainFindGenericPassword(
        None,
        len(SERVICE),
        SERVICE,
        len(ACCOUNT),
        ACCOUNT,
        ctypes.byref(length),
        ctypes.byref(data),
        None,
    )
    if status:
        raise ValueError(f"Gateway Keychain credential unavailable (status {status})")
    try:
        return ctypes.string_at(data, length.value).decode()
    finally:
        lib.SecKeychainItemFreeContent(None, data)


def provision():
    # SSH transports the scoped key directly into memory. Never print or put it in argv.
    script = """import pathlib,shlex,sys
path=pathlib.Path.home().joinpath('elegoo-neptune-2-3d-printer/.env')
for line in path.read_text().splitlines():
 if line.startswith('NEPTUNE_INGESTION_TOKEN='):
  values=shlex.split(line.split('=',1)[1],comments=True)
  if len(values)==1: sys.stdout.write(values[0]); break
"""
    result = subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "neptune",
            "python3 -",
        ],
        input=script.encode(),
        capture_output=True,
        timeout=30,
        check=True,
    )
    token = result.stdout
    if len(token) < 32 or any(c < 33 or c > 126 for c in token):
        raise ValueError("Scoped ingestion credential unavailable")
    try:
        existing = get().encode()
    except ValueError as error:
        if "status -25300" not in str(error):
            raise
    else:
        if not hmac.compare_digest(existing, token):
            raise ValueError("Existing gateway credential differs; review before replacement")
        return
    status = security().SecKeychainAddGenericPassword(
        None, len(SERVICE), SERVICE, len(ACCOUNT), ACCOUNT, len(token), token, None
    )
    if status:
        raise ValueError(f"Keychain creation failed (status {status})")
