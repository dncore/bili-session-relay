"""Public WebCrypto parameters of the document verification key, no private material."""
import base64
from relay.browser_api import _RSA_N, _RSA_E

def jwk():
    return {
        "kty":"RSA", "alg":"RSA-OAEP-256", "ext":True, "key_ops":["encrypt"],
        "n":base64.urlsafe_b64encode(_RSA_N.to_bytes((_RSA_N.bit_length()+7)//8,"big")).decode("ascii").rstrip("="),
        "e":base64.urlsafe_b64encode(_RSA_E.to_bytes(3,"big")).decode("ascii").rstrip("="),
    }
