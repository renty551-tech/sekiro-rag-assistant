import uvicorn

from sekiro_ai.config import Settings


if __name__ == "__main__":
    settings = Settings.from_env()
    uvicorn.run("sekiro_ai.api:app", host=settings.api_host, port=settings.api_port, reload=False)

