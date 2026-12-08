"""Minimal macOS Keychain wrapper through Security.framework; secrets never enter argv."""
import ctypes as c
import ctypes.util

P = c.c_void_p
_security_path = ctypes.util.find_library("Security")
_core_path = ctypes.util.find_library("CoreFoundation")
if _security_path and _core_path:
    security = c.CDLL(_security_path)
    core = c.CDLL(_core_path)
    core.CFStringCreateWithCString.argtypes = [P, c.c_char_p, c.c_uint32]
    core.CFStringCreateWithCString.restype = P
    core.CFDataCreate.argtypes = [P, c.c_void_p, c.c_long]
    core.CFDataCreate.restype = P
    core.CFDictionaryCreateMutable.argtypes = [P, c.c_long, P, P]
    core.CFDictionaryCreateMutable.restype = P
    core.CFDictionarySetValue.argtypes = [P, P, P]
    core.CFDataGetLength.argtypes = [P]
    core.CFDataGetLength.restype = c.c_long
    core.CFDataGetBytePtr.argtypes = [P]
    core.CFDataGetBytePtr.restype = c.POINTER(c.c_ubyte)
    core.CFRelease.argtypes = [P]
    security.SecItemAdd.argtypes = [P, P]
    security.SecItemAdd.restype = c.c_int
    security.SecItemUpdate.argtypes = [P, P]
    security.SecItemUpdate.restype = c.c_int
    security.SecItemCopyMatching.argtypes = [P, c.POINTER(P)]
    security.SecItemCopyMatching.restype = c.c_int
    security.SecItemDelete.argtypes = [P]
    security.SecItemDelete.restype = c.c_int
else:
    security = None
    core = None

def constant(name):
    return P.in_dll(security, name).value


def string(value):
    return core.CFStringCreateWithCString(None, value.encode("utf-8"), 0x08000100)


def dictionary(pairs):
    d = core.CFDictionaryCreateMutable(None, 0, None, None)
    for key, value in pairs:
        core.CFDictionarySetValue(d, P(key), P(value))
    return d


def keychain(action, account, value=None):
    if security is None or core is None:
        raise OSError("macOS Keychain unavailable")
    service = string("com.jia.dashboard.connection-lab")
    name = string(account)
    base = dictionary([(constant("kSecClass"), constant("kSecClassGenericPassword")),
                       (constant("kSecAttrService"), service),
                       (constant("kSecAttrAccount"), name)])
    try:
        if action == "set":
            encoded = value.encode("utf-8")
            buffer = c.create_string_buffer(encoded)
            data = core.CFDataCreate(None, buffer, len(encoded))
            try:
                update = dictionary([(constant("kSecValueData"), data)])
                try: status = security.SecItemUpdate(base, update)
                finally: core.CFRelease(update)
                if status == -25300:  # errSecItemNotFound
                    add = dictionary([(constant("kSecClass"), constant("kSecClassGenericPassword")),
                                      (constant("kSecAttrService"), service),
                                      (constant("kSecAttrAccount"), name),
                                      (constant("kSecValueData"), data)])
                    try: status = security.SecItemAdd(add, None)
                    finally: core.CFRelease(add)
                if status != 0: raise RuntimeError("Keychain write failed: " + str(status))
            finally: core.CFRelease(data)
        elif action == "get":
            query = dictionary([(constant("kSecClass"), constant("kSecClassGenericPassword")),
                                (constant("kSecAttrService"), service),
                                (constant("kSecAttrAccount"), name),
                                (constant("kSecReturnData"), c.c_void_p.in_dll(core, "kCFBooleanTrue").value),
                                (constant("kSecMatchLimit"), constant("kSecMatchLimitOne"))])
            result = P()
            try: status = security.SecItemCopyMatching(query, c.byref(result))
            finally: core.CFRelease(query)
            if status == -25300: return ""
            if status != 0: raise RuntimeError("Keychain read failed: " + str(status))
            try:
                length = core.CFDataGetLength(result)
                return bytes(core.CFDataGetBytePtr(result)[:length]).decode("utf-8")
            finally: core.CFRelease(result)
        elif action == "delete":
            status = security.SecItemDelete(base)
            if status not in (0, -25300): raise RuntimeError("Keychain delete failed")
        else: raise ValueError("invalid action")
    finally:
        core.CFRelease(base)
        core.CFRelease(service)
        core.CFRelease(name)
