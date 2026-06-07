from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import engine, Base
from app.routers import delegations, judges, categories, dimensions, teams, scores, rankings, appeals

Base.metadata.create_all(bind=engine)

app = FastAPI(title=settings.PROJECT_NAME)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(delegations.router, prefix=settings.API_V1_PREFIX)
app.include_router(judges.router, prefix=settings.API_V1_PREFIX)
app.include_router(categories.router, prefix=settings.API_V1_PREFIX)
app.include_router(dimensions.router, prefix=settings.API_V1_PREFIX)
app.include_router(teams.router, prefix=settings.API_V1_PREFIX)
app.include_router(scores.router, prefix=settings.API_V1_PREFIX)
app.include_router(rankings.router, prefix=settings.API_V1_PREFIX)
app.include_router(appeals.router, prefix=settings.API_V1_PREFIX)


@app.get("/")
def root():
    return {"message": settings.PROJECT_NAME, "version": "1.0.0"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}
