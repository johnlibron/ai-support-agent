from collections.abc import Callable

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


def default_token() -> Callable[[], str]:
    """Application Default Credentials: `gcloud auth application-default login` on a laptop, or the
    service account the agent runs as on Google Cloud."""
    import google.auth
    from google.auth.transport.requests import Request

    credentials, _ = google.auth.default(scopes=SCOPES)

    def token() -> str:
        if not credentials.valid:
            credentials.refresh(Request())
        return credentials.token

    return token
