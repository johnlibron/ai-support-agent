from collections.abc import Callable

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


def default_token() -> Callable[[], str]:
    """Application Default Credentials: `gcloud auth application-default login` on a laptop, or the
    service account the agent runs as on Google Cloud. Looked up on first use, not at startup."""
    state = {}

    def token() -> str:
        if "credentials" not in state:
            import google.auth

            state["credentials"], _ = google.auth.default(scopes=SCOPES)
        credentials = state["credentials"]
        if not credentials.valid:
            from google.auth.transport.requests import Request

            credentials.refresh(Request())
        return credentials.token

    return token
