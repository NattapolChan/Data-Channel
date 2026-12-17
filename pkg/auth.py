# Mock credentials: the bearer token is the caller's own id. An auth service would issue a real
# token here; the cloud verifies it through its Authenticator interface.
def bearer(identity: str) -> tuple[tuple[str, str], ...]:
    return (("authorization", f"Bearer {identity}"),)
