"""Windows current-user DPAPI adapter. Never falls back to clear text."""
import ctypes
import os
from ctypes import wintypes

class _Blob(ctypes.Structure):
    _fields_ = [("size",wintypes.DWORD),("data",ctypes.POINTER(ctypes.c_ubyte))]

def _crypt(payload,encrypt=True,scope="user"):
    if os.name!="nt": raise RuntimeError("Windows DPAPI is required")
    if scope not in {"user","local-machine"}: raise ValueError("Unsupported DPAPI scope")
    buf=ctypes.create_string_buffer(payload)
    src=_Blob(len(payload),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)))
    dst=_Blob()
    flags=0x01|(0x04 if scope=="local-machine" else 0)
    fn=ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    fn.argtypes=[ctypes.POINTER(_Blob),ctypes.c_wchar_p,ctypes.POINTER(_Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(_Blob)]
    fn.restype=wintypes.BOOL
    if not fn(ctypes.byref(src),"BiliSessionRelay",None,None,None,flags,ctypes.byref(dst)):
        raise ctypes.WinError()
    try:return ctypes.string_at(dst.data,dst.size)
    finally:ctypes.windll.kernel32.LocalFree(dst.data)
