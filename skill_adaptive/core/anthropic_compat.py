"""Instance-scoped compatibility for legacy AgentDojo and newer Anthropic SDKs."""
import inspect


def ensure_message_param_compat():
    """Let legacy AgentDojo construct messages with Anthropic SDK 2.x.

    Older AgentDojo calls ``MessageParam(...)`` as a TypedDict constructor.
    In SDK 2.x the exported type is a Union and cannot be instantiated. The
    SDK accepts the equivalent plain mapping as a message parameter.
    """
    from agentdojo.agent_pipeline.llms import anthropic_llm

    try:
        anthropic_llm.MessageParam(content=[], role="user")
    except TypeError:
        anthropic_llm.MessageParam = lambda **fields: fields


def ensure_temperature_compat(client):
    """Preserve temperature through extra_body when stream removed that keyword.

    Only this client's messages resource is wrapped. No AgentDojo/SDK source or
    process-global class is modified, and SDKs accepting temperature are left alone.
    """
    import anthropic

    resource = client.messages
    if getattr(resource, "_skill_adaptive_temperature_compat", False):
        return
    original = resource.stream
    if "temperature" in inspect.signature(original).parameters:
        return

    def stream(**kwargs):
        temperature = kwargs.pop("temperature", None)
        kwargs = {key: value for key, value in kwargs.items() if value is not anthropic.NOT_GIVEN}
        if temperature is not None and temperature is not anthropic.NOT_GIVEN:
            kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}), "temperature": temperature}
        return original(**kwargs)

    resource.stream = stream
    resource._skill_adaptive_temperature_compat = True
