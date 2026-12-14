import os
from typing import List, Optional
from pathlib import Path
import dspy
import litellm
from pydantic import BaseModel


class TextEntities(dspy.Signature):
    """Trích xuất các thực thể chính từ văn bản nguồn (thuộc các nhóm People, Organizations, Locations, Dates and Time Periods, Events, Creative Works, Concepts, Products).
    Thực thể trích xuất đóng vai trò subject hoặc object. Chỉ trích xuất tên riêng (người, tổ chức, địa danh, sự kiện, sản phẩm); KHÔNG trích xuất ngày tháng, số liệu, mệnh đề hay khái niệm chung."""

    source_text: str = dspy.InputField()
    entities: list[str] = dspy.OutputField(desc="Danh sách các thực thể là tên riêng, không gồm ngày/số/mệnh đề")


class ConversationEntities(dspy.Signature):
    """Trích xuất các thực thể chính từ đoạn hội thoại (thuộc các nhóm People, Organizations, Locations, Dates and Time Periods, Events, Creative Works, Concepts, Products).
    Thực thể trích xuất đóng vai trò subject hoặc object; xem xét cả thực thể được nhắc tới lẫn người tham gia hội thoại. Hãy trích xuất ĐẦY ĐỦ và chính xác."""

    source_text: str = dspy.InputField()
    entities: list[str] = dspy.OutputField(desc="Danh sách ĐẦY ĐỦ các thực thể chính")


class EntitiesResponse(BaseModel):
    """Structured response for entity extraction."""

    entities: List[str]


def _load_entities_prompt() -> str:
    """Load the entities prompt template from file."""
    prompt_path = Path(os.environ.get("KGGEN_PROMPTS_DIR") or Path(__file__).parent.parent / "prompts") / "entities.txt"
    return prompt_path.read_text(encoding="utf-8")


def _get_entities_litellm(
    input_data: str,
    model: str,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    temperature: float = 0.0,
) -> List[str]:
    prompt_template = _load_entities_prompt()
    user_prompt = f"""
Dưới đây là văn bản cần trích xuất thực thể:

<article>
{input_data}
</article>
    """

    # Build schema with additionalProperties: false (required by OpenAI)
    schema = EntitiesResponse.model_json_schema()
    schema["additionalProperties"] = False

    kwargs = {
        "model": model,
        "input": [
            {"role": "system", "content": prompt_template},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "entities_response",
                "schema": schema,
                "strict": True,
            }
        },
    }

    if api_key:
        kwargs["api_key"] = api_key
    if api_base:
        kwargs["api_base"] = api_base

    response = litellm.responses(**kwargs)
    # print(response.model_dump_json(indent=2))
    parsed = EntitiesResponse.model_validate_json(response.output[-1].content[0].text)
    return parsed.entities


def get_entities(
    input_data: str,
    is_conversation: bool = False,
    use_litellm_prompt: bool = False,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    temperature: float = 0.0,
) -> List[str]:
    if use_litellm_prompt and not is_conversation:
        return _get_entities_litellm(
            input_data,
            model=model,
            api_key=api_key,
            api_base=api_base,
            temperature=temperature,
        )

    extract = (
        dspy.Predict(ConversationEntities)
        if is_conversation
        else dspy.Predict(TextEntities)
    )
    result = extract(source_text=input_data)
    return result.entities
