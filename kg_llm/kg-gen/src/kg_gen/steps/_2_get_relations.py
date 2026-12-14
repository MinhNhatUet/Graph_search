import os
from typing import List, Tuple, Optional, Literal, Type
from pathlib import Path
import json
import dspy
import litellm
from pydantic import BaseModel, create_model, ValidationError


def parse_relations_response(
    raw_json: str,
    entities: List[str],
    response_model: Optional[Type[BaseModel]] = None,
) -> List[Tuple[str, str, str]]:
    """
    Parse a relations JSON response with graceful fallback.

    First attempts strict Pydantic validation. If that fails (e.g., due to
    EntityLiteral validation), falls back to raw JSON parsing and filters
    out items with invalid subject/object.

    Args:
        raw_json: The raw JSON string from the LLM response
        entities: List of valid entity strings
        response_model: Optional Pydantic model for strict validation

    Returns:
        List of (subject, predicate, object) tuples with valid entities
    """
    entities_set = set(entities)

    # Try strict Pydantic validation first if model provided
    if response_model is not None:
        try:
            parsed = response_model.model_validate_json(raw_json)
            return [(r.subject, r.predicate, r.object) for r in parsed.relations]
        except ValidationError:
            pass  # Fall through to JSON parsing

    # Fallback: parse as raw JSON and filter
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return []

    # Handle both {"relations": [...]} and direct list formats
    items = data.get("relations", data) if isinstance(data, dict) else data

    if not isinstance(items, list):
        return []

    relations = []
    for item in items:
        if not isinstance(item, dict):
            continue

        subject = item.get("subject")
        predicate = item.get("predicate")
        obj = item.get("object")

        # Skip if missing required fields
        if not all([subject, predicate, obj]):
            continue

        # Skip if subject or object not in valid entities
        if subject not in entities_set or obj not in entities_set:
            continue

        relations.append((subject, predicate, obj))

    return relations


def _load_relations_prompt() -> str:
    """Load the relations prompt template from file."""
    prompt_path = Path(os.environ.get("KGGEN_PROMPTS_DIR") or Path(__file__).parent.parent / "prompts") / "relations.txt"
    return prompt_path.read_text(encoding="utf-8")


def _create_relations_model(entities: List[str]):
    """Dynamically create Pydantic models with entity literals for subject/object."""
    # Create a Literal type from the entities list
    EntityLiteral = Literal[tuple(entities)]  # type: ignore

    # Create RelationItem with constrained subject/object
    RelationItem = create_model(
        "RelationItem",
        subject=(EntityLiteral, ...),
        predicate=(str, ...),
        object=(EntityLiteral, ...),
    )

    # Create RelationsResponse containing list of RelationItem
    RelationsResponse = create_model(
        "RelationsResponse",
        relations=(List[RelationItem], ...),
    )

    return RelationItem, RelationsResponse


def _get_relations_litellm(
    input_data: str,
    entities: List[str],
    model: str,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    temperature: float = 0.0,
) -> List[Tuple[str, str, str]]:
    prompt_template = _load_relations_prompt()
    entities_str = "\n".join(f"- {e}" for e in entities)
    user_prompt = f"""
Dưới đây là danh sách các thực thể đã được trích xuất trước đó từ văn bản nguồn:

<entities>
{entities_str}
</entities>

Dưới đây là văn bản nguồn cần phân tích:

<text>
{input_data}
</text>
    """

    # Create dynamic model with entity constraints
    _, RelationsResponse = _create_relations_model(entities)

    # Build schema with additionalProperties: false (required by OpenAI)
    schema = RelationsResponse.model_json_schema()
    schema["additionalProperties"] = False
    # Also need to set additionalProperties on nested objects
    if "$defs" in schema:
        for def_schema in schema["$defs"].values():
            if def_schema.get("type") == "object":
                def_schema["additionalProperties"] = False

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
                "name": "relations_response",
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
    raw_json = response.output[-1].content[0].text
    return parse_relations_response(raw_json, entities, RelationsResponse)


def extraction_sig(
    Relation: BaseModel, is_conversation: bool, context: str = ""
) -> dspy.Signature:
    if not is_conversation:

        class ExtractTextRelations(dspy.Signature):
            __doc__ = f"""Trích xuất các bộ ba subject-predicate-object từ văn bản nguồn.
      Subject và object bắt buộc phải nằm trong danh sách entities đã cung cấp (được trích xuất từ cùng văn bản nguồn).
      Chỉ dùng predicate trong danh sách đóng: subsidiary_of, owns, invests_in, acquired, founded_by, holds_position, works_for, partner_of, organizes, sponsors, participates_in, develops, operates, produces, located_in, part_of. Bỏ qua quan hệ ngoài danh sách. Ưu tiên chính xác hơn đầy đủ. {context}"""

            source_text: str = dspy.InputField()
            entities: list[str] = dspy.InputField()
            relations: list[Relation] = dspy.OutputField(
                desc="Danh sách bộ ba có predicate thuộc danh sách đóng; để trống nếu không có."
            )

        return ExtractTextRelations
    else:

        class ExtractConversationRelations(dspy.Signature):
            __doc__ = f"""Trích xuất các bộ ba subject-predicate-object từ hội thoại, bao gồm:
      1. Quan hệ giữa các khái niệm được thảo luận
      2. Quan hệ giữa người nói và khái niệm (ví dụ: user hỏi về X)
      3. Quan hệ giữa những người nói với nhau (ví dụ: assistant trả lời user)
      Subject và object bắt buộc phải khớp chính xác với các mục trong danh sách entities đã trích xuất từ cùng văn bản nguồn.
      Hãy làm đầy đủ, chính xác và trung thực với văn bản gốc. {context}"""

            source_text: str = dspy.InputField()
            entities: list[str] = dspy.InputField()
            relations: list[Relation] = dspy.OutputField(
                desc="Danh sách bộ ba subject-predicate-object có subject và object khớp chính xác với danh sách entities. Trích xuất đầy đủ."
            )

        return ExtractConversationRelations


def fallback_extraction_sig(
    entities, is_conversation, context: str = ""
) -> dspy.Signature:
    """This fallback extraction does not strictly type the subject and object strings."""

    entities_str = "\n- ".join(entities)

    class Relation(BaseModel):
        # TODO: should use literal's here instead.
        __doc__ = f"""Bộ ba subject-predicate-object của đồ thị tri thức. Thực thể subject và object phải là một trong: {entities_str}"""

        subject: str = dspy.InputField(desc="Thực thể subject", examples=["Kevin"])
        predicate: str = dspy.InputField(desc="Nhãn quan hệ predicate", examples=["is brother of"])
        object: str = dspy.InputField(desc="Thực thể object", examples=["Vicky"])

    return Relation, extraction_sig(Relation, is_conversation, context)


def _filter_entities(entities: List[str]) -> List[str]:
    """Filter out entities that contain backslashes."""
    return [e for e in entities if '"' not in e] # not received by oai api


def get_relations(
    input_data: str,
    entities: list[str],
    is_conversation: bool = False,
    context: str = "",
    use_litellm_prompt: bool = False,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    temperature: float = 0.0,
) -> List[Tuple[str, str, str]]:
    # Filter out entities containing backslashes
    entities = _filter_entities(entities)

    if use_litellm_prompt and not is_conversation:
        return _get_relations_litellm(
            input_data,
            entities,
            model=model,
            api_key=api_key,
            api_base=api_base,
            temperature=temperature,
        )

    class Relation(BaseModel):
        """Bộ ba subject-predicate-object của đồ thị tri thức."""

        subject: str = dspy.InputField(desc="Thực thể subject", examples=["Kevin"])
        predicate: str = dspy.InputField(desc="Nhãn quan hệ predicate", examples=["is brother of"])
        object: str = dspy.InputField(desc="Thực thể object", examples=["Vicky"])

    ExtractRelations = extraction_sig(Relation, is_conversation, context)

    try:
        extract = dspy.Predict(ExtractRelations)
        result = extract(source_text=input_data, entities=entities)
        return [(r.subject, r.predicate, r.object) for r in result.relations]

    except Exception as _:
        # print("get_relations: fallback extraction")
        Relation, ExtractRelations = fallback_extraction_sig(
            entities, is_conversation, context
        )
        extract = dspy.Predict(ExtractRelations)
        result = extract(source_text=input_data, entities=entities)

        class FixedRelations(dspy.Signature):
            """Chỉnh sửa các quan hệ sao cho mọi subject và object đều khớp chính xác với một thực thể trong danh sách entities. Giữ nguyên predicate. Ý nghĩa của mỗi quan hệ phải trung thực với văn bản gốc. Nếu không thể giữ nguyên ý nghĩa so với văn bản nguồn thì loại bỏ quan hệ đó."""

            source_text: str = dspy.InputField()
            entities: list[str] = dspy.InputField()
            relations: list[Relation] = dspy.InputField()
            fixed_relations: list[Relation] = dspy.OutputField()

        fix = dspy.ChainOfThought(FixedRelations)

        fix_res = fix(
            source_text=input_data, entities=entities, relations=result.relations
        )

        good_relations = []
        for rel in fix_res.fixed_relations:
            if rel.subject in entities and rel.object in entities:
                good_relations.append(rel)
        return [(r.subject, r.predicate, r.object) for r in good_relations]
