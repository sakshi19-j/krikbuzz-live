from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.ai import AIConfigurationError, AIProviderUnavailable
from app.auth import AuthConfigurationError
from app.database import DatabaseConfigurationError
from app.routes import router

app = FastAPI(title="Krikbuzz Live API")
app.include_router(router)


@app.exception_handler(DatabaseConfigurationError)
async def database_configuration_error_handler(_, exc: DatabaseConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(AuthConfigurationError)
async def auth_configuration_error_handler(_, exc: AuthConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(AIConfigurationError)
async def ai_configuration_error_handler(_, exc: AIConfigurationError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(AIProviderUnavailable)
async def ai_provider_error_handler(_, exc: AIProviderUnavailable) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
