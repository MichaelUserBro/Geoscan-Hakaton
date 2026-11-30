from fastapi import FastAPI

app = FastAPI(title="GeoRaster", version="1", docs_url=None, redoc_url=None)


@app.get("/api/health")
def health() -> dict[str, str | int]:
    return {"status": "ok", "api_version": 1}
