"""Scratch script: one plain LLM call, no tools. Run from backend/:

uv run python -m scripts.hello_llm
"""

from groq.types.chat import ChatCompletionMessageParam

from app.agent.llm import make_client
from app.config import get_settings


def main() -> None:
    client = make_client()
    messages: list[ChatCompletionMessageParam] = [
        {
            "role": "system",
            "content": "You are a customer support assistant for a Finnish web shop. "
            "Answer in one short sentence.",
        },
        {"role": "user", "content": "How many days do I have to return an order in Finland?"},
    ]
    response = client.chat.completions.create(
        model=get_settings().groq_model,
        messages=messages,
        temperature=0.2,
    )

    choice = response.choices[0]
    print("answer:       ", choice.message.content)
    print("finish_reason:", choice.finish_reason)
    print("usage:        ", response.usage)


if __name__ == "__main__":
    main()
