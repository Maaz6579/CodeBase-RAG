from pydantic import BaseModel, Field, HttpUrl


class ImportUrlRequest(BaseModel):
    url: HttpUrl


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    project_id: str
    limit: int = Field(default=8, ge=1, le=30)

