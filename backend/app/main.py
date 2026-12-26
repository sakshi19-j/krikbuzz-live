from fastapi import FastAPI

app = FastAPI(title="Krikbuzz Live API")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
