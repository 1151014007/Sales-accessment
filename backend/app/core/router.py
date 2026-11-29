"""GET /settings/capabilities：只暴露开关/模型名称/限额/是否配置，任何角色不返回密钥。"""
from fastapi import APIRouter, Depends, Request

from app.auth.service import get_actor
from app.contracts import Actor

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


@router.get("/capabilities")
async def capabilities(request: Request, actor: Actor = Depends(get_actor)):
    cfg = request.app.state.settings
    return {
        "cloud_enabled": cfg.cloud_enabled,
        "cloud_bulk_enabled": cfg.cloud_bulk_enabled,
        "cloud_daily_call_limit": cfg.cloud_daily_call_limit,
        "cloud_daily_token_limit": cfg.cloud_daily_token_limit,
        "chat": {"model": cfg.answer_model, "configured": cfg.chat_configured},
        "embedding": {"model": cfg.text_embedding_model, "dimension": cfg.text_embedding_dimension,
                      "configured": cfg.embedding_configured},
        "web_search": {"provider": cfg.web_search_provider, "enabled": cfg.web_search_enabled,
                       "model": cfg.web_search_model if cfg.web_search_provider == "aliyun" else None,
                       "configured": cfg.web_search_configured},
        "exam": {
            "first_exam_wait_hours": cfg.first_exam_wait_hours,
            "retake_wait_hours": cfg.retake_wait_hours,
            "original_count": cfg.exam_original_count,
            "generated_count": cfg.exam_generated_count,
            "objective_max_score": cfg.exam_objective_max_score,
            "subjective_max_score": cfg.exam_subjective_max_score,
        },
        "generate_batch_max_questions": cfg.generate_batch_max_questions,
    }
