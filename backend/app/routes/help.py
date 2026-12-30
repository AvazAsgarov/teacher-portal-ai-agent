"""Help articles, shown by the interface exactly as written."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import help as articles

router = APIRouter()


class HelpArticle(BaseModel):
    id: str
    title: str
    steps: list[str]
    page: str
    target: str
    example: str | None


@router.get("/help/{article_id}")
def article(article_id: str) -> HelpArticle:
    found = articles.load().get(article_id)
    if found is None:
        raise HTTPException(404, "Belə bir kömək məqaləsi yoxdur.")
    return HelpArticle.model_validate(found, from_attributes=True)
