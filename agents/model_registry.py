"""
Model Registry - Central configuration for all LLM models.

Add new models here and the system will auto-configure them.
No need to change code elsewhere - just update this registry.

Usage:
    from agents.model_registry import get_model_config, create_model

    # Get config for a model
    config = get_model_config("gpt-5.4-mini")

    # Create Pydantic AI model instance
    model = create_model("gpt-5.4-mini")
    model = create_model("claude-sonnet-4-6")
    model = create_model("gemini-2.5-flash")

    # Use with Agent
    from pydantic_ai import Agent
    agent = Agent(model)
"""

from typing import Dict, Any, Optional, Literal
from dataclasses import dataclass, field

from shared.config import get_settings

settings = get_settings()


# =============================================================================
# MODEL CONFIGURATION
# =============================================================================

@dataclass
class ModelConfig:
    """Configuration for a specific LLM model."""

    # Model identification
    model_id: str                    # Full model ID (e.g., "gpt-5.4-mini")
    provider: str                    # Provider name: openai, anthropic, google, etc.
    display_name: str                # Human-readable name

    # Capabilities
    supports_temperature: bool = True
    supports_streaming: bool = True
    supports_tools: bool = True
    supports_vision: bool = False
    supports_json_mode: bool = True

    # Defaults
    default_temperature: float = 0.0
    max_tokens: int = 4096
    context_length: Optional[int] = None      # Total context window size

    # Pricing (USD per 1M tokens)
    input_price: Optional[float] = None    # Input cost per 1M tokens
    output_price: Optional[float] = None   # Output cost per 1M tokens
    cached_input_price: Optional[float] = None  # Cached/hit input cost per 1M tokens

    # Speed (measured via provider's own API, source: artificialanalysis.ai, March 2026)
    output_speed_tps: Optional[float] = None  # Output tokens per second (median P50)

    # Constraints
    temperature_range: tuple = (0.0, 2.0)
    fixed_temperature: Optional[float] = None  # If model only supports one value

    # Extra kwargs for the provider
    extra_kwargs: Dict[str, Any] = field(default_factory=dict)


# =============================================================================
# MODEL REGISTRY - ADD NEW MODELS HERE
# Last updated: 2026-03-22
# =============================================================================

MODEL_REGISTRY: Dict[str, ModelConfig] = {
    # =========================================================================
    # OPENAI MODELS
    # Docs: https://developers.openai.com/api/docs/models
    # =========================================================================

    # --- GPT-5.4 series (Latest flagship - March 2026) ---
    "gpt-5.4": ModelConfig(
        model_id="gpt-5.4",
        provider="openai",
        display_name="GPT-5.4",
        supports_vision=True,
        max_tokens=128000,
        input_price=2.50,
        output_price=15.00,
        cached_input_price=0.25,
        output_speed_tps=86.0,
    ),
    "gpt-5.4-mini": ModelConfig(
        model_id="gpt-5.4-mini",
        provider="openai",
        display_name="GPT-5.4 Mini",
        supports_vision=True,
        max_tokens=128000,
        input_price=0.75,
        output_price=4.50,
        cached_input_price=0.075,
        output_speed_tps=220.0,
    ),
    "gpt-5.4-nano": ModelConfig(
        model_id="gpt-5.4-nano",
        provider="openai",
        display_name="GPT-5.4 Nano",
        supports_vision=True,
        max_tokens=128000,
        input_price=0.20,
        output_price=1.25,
        cached_input_price=0.02,
        output_speed_tps=205.0,
    ),
    "gpt-5.4-pro": ModelConfig(
        model_id="gpt-5.4-pro",
        provider="openai",
        display_name="GPT-5.4 Pro",
        supports_vision=True,
        supports_temperature=False,
        max_tokens=128000,
        input_price=30.00,
        output_price=180.00,
        output_speed_tps=82.0,
    ),

    # --- GPT-5.2 series (December 2025) ---
    "gpt-5.2": ModelConfig(
        model_id="gpt-5.2",
        provider="openai",
        display_name="GPT-5.2",
        supports_vision=True,
        max_tokens=128000,
        input_price=0.875,
        output_price=7.00,
        cached_input_price=0.175,
        output_speed_tps=81.0,
    ),
    "gpt-5.2-pro": ModelConfig(
        model_id="gpt-5.2-pro",
        provider="openai",
        display_name="GPT-5.2 Pro",
        supports_vision=True,
        supports_temperature=False,
        max_tokens=128000,
        input_price=10.50,
        output_price=84.00,
        output_speed_tps=63.0,
    ),

    # --- GPT-5.1 series (November 2025) ---
    "gpt-5.1": ModelConfig(
        model_id="gpt-5.1",
        provider="openai",
        display_name="GPT-5.1",
        supports_vision=True,
        max_tokens=128000,
        input_price=0.625,
        output_price=5.00,
        cached_input_price=0.125,
        output_speed_tps=65.0,
    ),

    # --- GPT-5 series (August 2025) ---
    "gpt-5": ModelConfig(
        model_id="gpt-5",
        provider="openai",
        display_name="GPT-5",
        supports_vision=True,
        max_tokens=128000,
        input_price=0.625,
        output_price=5.00,
        cached_input_price=0.125,
        output_speed_tps=64.0,
    ),
    "gpt-5-pro": ModelConfig(
        model_id="gpt-5-pro",
        provider="openai",
        display_name="GPT-5 Pro",
        supports_vision=True,
        supports_temperature=False,
        max_tokens=128000,
        input_price=15.00,
        output_price=120.00,
        output_speed_tps=58.0,
    ),

    # --- o-series (Reasoning models) - NO temperature support ---
    # Temperature must be omitted entirely for these models.
    "o3": ModelConfig(
        model_id="o3",
        provider="openai",
        display_name="o3",
        supports_temperature=False,
        supports_vision=True,
        max_tokens=100000,
        input_price=2.00,
        output_price=8.00,
        cached_input_price=0.50,
        output_speed_tps=55.0,
    ),
    "o4-mini": ModelConfig(
        model_id="o4-mini",
        provider="openai",
        display_name="o4 Mini",
        supports_temperature=False,
        supports_vision=True,
        max_tokens=100000,
        input_price=1.10,
        output_price=4.40,
        cached_input_price=0.275,
        output_speed_tps=123.0,
    ),
    "o3-mini": ModelConfig(
        model_id="o3-mini",
        provider="openai",
        display_name="o3 Mini",
        supports_temperature=False,
        max_tokens=100000,
        input_price=1.10,
        output_price=4.40,
        cached_input_price=0.55,
        output_speed_tps=152.0,
    ),

    # =========================================================================
    # ANTHROPIC MODELS
    # Docs: https://platform.claude.com/docs/en/about-claude/models/overview
    # =========================================================================

    # --- Claude 4.6 series (Latest - February 2026) ---
    "claude-opus-4-6": ModelConfig(
        model_id="claude-opus-4-6",
        provider="anthropic",
        display_name="Claude Opus 4.6",
        max_tokens=128000,
        supports_vision=True,
        input_price=5.00,
        output_price=25.00,
        cached_input_price=0.50,
        output_speed_tps=54.0,
    ),
    "claude-sonnet-4-6": ModelConfig(
        model_id="claude-sonnet-4-6",
        provider="anthropic",
        display_name="Claude Sonnet 4.6",
        max_tokens=64000,
        supports_vision=True,
        input_price=3.00,
        output_price=15.00,
        cached_input_price=0.30,
        output_speed_tps=63.0,
    ),

    # --- Claude 4.5 series (September-November 2025) ---
    "claude-opus-4-5": ModelConfig(
        model_id="claude-opus-4-5-20251101",
        provider="anthropic",
        display_name="Claude Opus 4.5",
        max_tokens=64000,
        supports_vision=True,
        input_price=5.00,
        output_price=25.00,
        cached_input_price=0.50,
        output_speed_tps=52.0,
    ),
    "claude-sonnet-4-5": ModelConfig(
        model_id="claude-sonnet-4-5-20250929",
        provider="anthropic",
        display_name="Claude Sonnet 4.5",
        max_tokens=64000,
        supports_vision=True,
        input_price=3.00,
        output_price=15.00,
        cached_input_price=0.30,
        output_speed_tps=54.0,
    ),
    "claude-haiku-4-5": ModelConfig(
        model_id="claude-haiku-4-5-20251001",
        provider="anthropic",
        display_name="Claude Haiku 4.5",
        max_tokens=64000,
        supports_vision=True,
        input_price=1.00,
        output_price=5.00,
        cached_input_price=0.10,
        output_speed_tps=106.0,
    ),

    # --- Claude 4.1 (August 2025) ---
    "claude-opus-4-1": ModelConfig(
        model_id="claude-opus-4-1-20250805",
        provider="anthropic",
        display_name="Claude Opus 4.1",
        max_tokens=32000,
        supports_vision=True,
        input_price=15.00,
        output_price=75.00,
        cached_input_price=1.50,
        output_speed_tps=52.0,
    ),

    # --- Claude 4 series (May 2025) ---
    "claude-sonnet-4": ModelConfig(
        model_id="claude-sonnet-4-20250514",
        provider="anthropic",
        display_name="Claude Sonnet 4",
        max_tokens=64000,
        supports_vision=True,
        input_price=3.00,
        output_price=15.00,
        cached_input_price=0.30,
        output_speed_tps=54.0,
    ),
    "claude-opus-4": ModelConfig(
        model_id="claude-opus-4-20250514",
        provider="anthropic",
        display_name="Claude Opus 4",
        max_tokens=32000,
        supports_vision=True,
        input_price=15.00,
        output_price=75.00,
        cached_input_price=1.50,
        output_speed_tps=54.0,
    ),

    # =========================================================================
    # GOOGLE MODELS
    # Docs: https://ai.google.dev/gemini-api/docs/models
    # =========================================================================

    # --- Gemini 3 series (Latest - Preview) ---
    "gemini-3.1-pro": ModelConfig(
        model_id="gemini-3.1-pro-preview",
        provider="google",
        display_name="Gemini 3.1 Pro",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=56000,
        input_price=2.00,
        output_price=12.00,
        output_speed_tps=120.0,
    ),
    "gemini-3-flash": ModelConfig(
        model_id="gemini-3-flash-preview",
        provider="google",
        display_name="Gemini 3 Flash",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=56000,
        input_price=0.50,
        output_price=3.00,
        output_speed_tps=218.0,
    ),
    "gemini-3.1-flash-lite": ModelConfig(
        model_id="gemini-3.1-flash-lite-preview",
        provider="google",
        display_name="Gemini 3.1 Flash Lite",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=56000,
        input_price=0.25,
        output_price=1.50,
        output_speed_tps=382.0,
    ),

    # --- Gemini Deep Research (Long-running agent, minutes per query) ---
    "gemini-deep-research": ModelConfig(
        model_id="deep-research-pro-preview-12-2025",
        provider="google",
        display_name="Gemini Deep Research",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=65536,
        input_price=2.00,   # Charged at Gemini 3 Pro rates
        output_price=12.00,
        output_speed_tps=None,  # Long-running agent, not measured in t/s
    ),

    # --- Gemini 2.5 series (Stable) ---
    "gemini-2.5-pro": ModelConfig(
        model_id="gemini-2.5-pro",
        provider="google",
        display_name="Gemini 2.5 Pro",
        supports_vision=True,
        max_tokens=65536,
        input_price=1.25,
        output_price=10.00,
        output_speed_tps=133.0,
    ),
    "gemini-2.5-flash": ModelConfig(
        model_id="gemini-2.5-flash",
        provider="google",
        display_name="Gemini 2.5 Flash",
        supports_vision=True,
        max_tokens=65536,
        input_price=0.30,
        output_price=2.50,
        output_speed_tps=216.0,
    ),
    "gemini-2.5-flash-lite": ModelConfig(
        model_id="gemini-2.5-flash-lite",
        provider="google",
        display_name="Gemini 2.5 Flash Lite",
        supports_vision=True,
        max_tokens=65536,
        input_price=0.10,
        output_price=0.40,
        output_speed_tps=393.0,
    ),

    # =========================================================================
    # DEEPSEEK MODELS
    # Docs: https://api-docs.deepseek.com/quick_start/pricing
    # Note: DeepSeek uses OpenAI-compatible API (base_url: https://api.deepseek.com)
    # Both models run DeepSeek-V3.2 (128K context)
    # =========================================================================

    "deepseek-chat": ModelConfig(
        model_id="deepseek-chat",
        provider="deepseek",
        display_name="DeepSeek Chat (V3.2)",
        max_tokens=8192,
        supports_vision=False,
        input_price=0.28,
        output_price=0.42,
        cached_input_price=0.028,
        output_speed_tps=80.0,
    ),
    "deepseek-reasoner": ModelConfig(
        model_id="deepseek-reasoner",
        provider="deepseek",
        display_name="DeepSeek Reasoner (V3.2)",
        max_tokens=64000,
        supports_vision=False,
        supports_temperature=False,
        input_price=0.28,
        output_price=0.42,
        cached_input_price=0.028,
        output_speed_tps=34.0,
    ),

    # =========================================================================
    # MINIMAX MODELS
    # Docs: https://platform.minimax.io/docs/guides/models-intro
    # OpenAI-compatible API (base_url: https://api.minimax.io/v1)
    # Temperature range: (0.0, 1.0] — values outside return error
    # =========================================================================

    # --- OpenRouter models ---
    "or-minimax-m2.7": ModelConfig(
        model_id="minimax/minimax-m2.7",
        provider="openrouter",
        display_name="MiniMax M2.7 (OpenRouter)",
        supports_vision=True,
        supports_tools=True,
        max_tokens=131072,
        context_length=204800,
        temperature_range=(0.0, 1.0),
        default_temperature=1.0,
        input_price=0.30,
        output_price=1.20,
        output_speed_tps=48.0,
        extra_kwargs={"no_tool_choice_required": True},  # only supports auto/none
    ),
    # Note: OpenRouter only has minimax/minimax-m2.7 (no highspeed/fp8 variants).
    # For direct MiniMax API highspeed, use "minimax-m2.7-highspeed" key above.
    "or-gemini-3.1-pro": ModelConfig(
        model_id="google/gemini-3.1-pro-preview",
        provider="openrouter",
        display_name="Gemini 3.1 Pro Preview (OpenRouter)",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=56000,
        context_length=1048576,
        input_price=2.00,
        output_price=12.00,
        output_speed_tps=120.0,
    ),
    "or-gemini-3.1-pro-tools": ModelConfig(
        model_id="google/gemini-3.1-pro-preview-customtools",
        provider="openrouter",
        display_name="Gemini 3.1 Pro Preview Custom Tools (OpenRouter)",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=56000,
        context_length=1048576,
        input_price=2.00,
        output_price=12.00,
        output_speed_tps=120.0,
    ),
    "or-gemini-2.5-pro": ModelConfig(
        model_id="google/gemini-2.5-pro",
        provider="openrouter",
        display_name="Gemini 2.5 Pro (OpenRouter)",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=65536,
        context_length=1048576,
        input_price=1.25,
        output_price=10.00,
        output_speed_tps=133.0,
    ),
    "or-gemini-2.5-flash": ModelConfig(
        model_id="google/gemini-2.5-flash",
        provider="openrouter",
        display_name="Gemini 2.5 Flash (OpenRouter)",
        supports_vision=True,
        default_temperature=1.0,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.30,
        output_price=2.50,
        output_speed_tps=216.0,
    ),
    "or-deepseek-chat": ModelConfig(
        model_id="deepseek/deepseek-chat-v3-0324",
        provider="openrouter",
        display_name="DeepSeek Chat V3 (OpenRouter)",
        max_tokens=8192,
        context_length=163840,
        input_price=0.28,
        output_price=0.42,
        output_speed_tps=80.0,
    ),
    "or-qwen3.5-397b": ModelConfig(
        model_id="qwen/qwen3.5-397b-a17b",
        provider="openrouter",
        display_name="Qwen 3.5 397B A17B (OpenRouter)",
        supports_vision=True,
        max_tokens=65536,
        context_length=262144,
        input_price=0.39,
        output_price=2.34,
    ),
    "or-deepseek-v3.2": ModelConfig(
        model_id="deepseek/deepseek-v3.2",
        provider="openrouter",
        display_name="DeepSeek V3.2 (OpenRouter)",
        supports_vision=False,
        max_tokens=8192,
        context_length=163840,
        input_price=0.26,
        output_price=0.38,
    ),

    # --- OpenRouter tier-system fallback models (provider-fallback half) ---
    # Prices below are provider list prices (USD per 1M tokens), May 2026.
    # Note: OpenRouter shows temporary promos (qwen ~35% off, deepseek-v4-pro
    # 75% off until 2026-05-31) — list prices kept here for stable cost tracking.
    "or-qwen3.7-plus": ModelConfig(
        model_id="qwen/qwen3.7-plus",
        provider="openrouter",
        display_name="Qwen3.7 Plus (OpenRouter)",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.40,
        output_price=1.60,
    ),
    "or-qwen3.6-plus": ModelConfig(
        model_id="qwen/qwen3.6-plus",
        provider="openrouter",
        display_name="Qwen3.6 Plus (OpenRouter)",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.50,
        output_price=3.00,
    ),
    "or-qwen3.5-flash": ModelConfig(
        model_id="qwen/qwen3.5-flash-02-23",
        provider="openrouter",
        display_name="Qwen3.5 Flash (OpenRouter)",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.10,
        output_price=0.40,
    ),
    "or-deepseek-v4-pro": ModelConfig(
        model_id="deepseek/deepseek-v4-pro",
        provider="openrouter",
        display_name="DeepSeek V4 Pro (OpenRouter)",
        supports_vision=False,
        max_tokens=65536,
        context_length=163840,
        input_price=1.74,
        output_price=3.48,
        cached_input_price=0.0036,
    ),
    "or-deepseek-v4-flash": ModelConfig(
        model_id="deepseek/deepseek-v4-flash",
        provider="openrouter",
        display_name="DeepSeek V4 Flash (OpenRouter)",
        supports_vision=False,
        max_tokens=65536,
        context_length=163840,
        input_price=0.112,
        output_price=0.224,
        cached_input_price=0.0028,
    ),
    # The same models the Wafer/Baseten/Alibaba cells serve, pinned by version so
    # a retry on OpenRouter never lands on another revision (LLM_CHAIN_V2,
    # agent_models.MODEL_CHAINS). Probed 2026-12-18/19: both answer with
    # max_tokens=60000; the smallest V4.1 endpoint allows 65,536 output tokens.
    # Prices: openrouter.ai/api/v1/models (lowest endpoint), 2026-12-19.
    "or-deepseek-v4.1-flash-1017": ModelConfig(
        model_id="deepseek/deepseek-v4.1-flash-1017",
        provider="openrouter",
        display_name="DeepSeek V4.1 Flash 1017 (OpenRouter)",
        supports_vision=False,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.10,
        output_price=0.40,
        cached_input_price=0.002,
    ),
    "or-deepseek-v4-flash-0731": ModelConfig(
        model_id="deepseek/deepseek-v4-flash-0731",
        provider="openrouter",
        display_name="DeepSeek V4 Flash 0731 (OpenRouter)",
        supports_vision=False,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.06,
        output_price=0.18,
        cached_input_price=0.015,
    ),
    "or-mimo-v2-pro": ModelConfig(
        model_id="xiaomi/mimo-v2-pro",
        provider="openrouter",
        display_name="MiMo V2 Pro (OpenRouter)",
        supports_vision=False,
        max_tokens=131072,
        context_length=1048576,
        input_price=1.00,
        output_price=3.00,
    ),
    "or-glm-5-turbo": ModelConfig(
        model_id="z-ai/glm-5-turbo",
        provider="openrouter",
        display_name="GLM-5 Turbo (OpenRouter)",
        supports_vision=False,
        max_tokens=131072,
        context_length=202752,
        input_price=1.20,
        output_price=4.00,
    ),
    "or-gemma-4-31b": ModelConfig(
        model_id="google/gemma-4-31b-it",
        provider="openrouter",
        display_name="Gemma 4 31B IT (OpenRouter)",
        supports_vision=False,
        supports_tools=True,
        max_tokens=131072,
        context_length=262144,
        input_price=0.15,
        output_price=0.30,
    ),

    # --- MiniMax M2.7 (Latest - March 2026) ---
    "minimax-m2.7": ModelConfig(
        model_id="MiniMax-M2.7",
        provider="minimax",
        display_name="MiniMax M2.7",
        supports_vision=True,
        max_tokens=65536,
        temperature_range=(0.0, 1.0),
        default_temperature=1.0,
        input_price=0.30,
        output_price=1.20,
        output_speed_tps=48.0,
    ),
    "minimax-m2.7-highspeed": ModelConfig(
        model_id="MiniMax-M2.7-highspeed",
        provider="minimax",
        display_name="MiniMax M2.7 Highspeed",
        supports_vision=True,
        max_tokens=65536,
        temperature_range=(0.0, 1.0),
        default_temperature=1.0,
        input_price=0.30,
        output_price=1.20,
        output_speed_tps=72.0,
    ),

    # --- MiniMax M2.5 (February 2026) ---
    "minimax-m2.5": ModelConfig(
        model_id="MiniMax-M2.5",
        provider="minimax",
        display_name="MiniMax M2.5",
        supports_vision=True,
        max_tokens=65536,
        temperature_range=(0.0, 1.0),
        default_temperature=1.0,
        input_price=0.30,
        output_price=1.20,
        output_speed_tps=45.0,
    ),
    "minimax-m2.5-highspeed": ModelConfig(
        model_id="MiniMax-M2.5-highspeed",
        provider="minimax",
        display_name="MiniMax M2.5 Highspeed",
        supports_vision=True,
        max_tokens=65536,
        temperature_range=(0.0, 1.0),
        default_temperature=1.0,
        input_price=0.30,
        output_price=1.20,
        output_speed_tps=68.0,
    ),

    # =========================================================================
    # ALIBABA (QWEN) MODELS
    # Docs: https://www.alibabacloud.com/help/en/model-studio/models
    # OpenAI-compatible API (base_url: https://dashscope-intl.aliyuncs.com/compatible-mode/v1)
    # Pricing: International region, base tier (USD per 1M tokens)
    # =========================================================================

    # --- Qwen3.7 series (June 2026) ---
    "qwen3.7-plus": ModelConfig(
        model_id="qwen3.7-plus",
        provider="alibaba",
        display_name="Qwen3.7 Plus",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.4,
        output_price=1.6,
    ),
    # Head model for the two reranker slots (see agents/utils/agent_models.py
    # `_RERANKER`). Prices are the Singapore/international BASE tier (input
    # <= 32K); the model is tiered above that (~3x to 256K, ~6x to 1M) — see
    # migration 152 for the full note. Cache-read is $0.003/1M.
    "qwen3.7-flash": ModelConfig(
        model_id="qwen3.7-flash",
        provider="alibaba",
        display_name="Qwen3.7 Flash",
        supports_vision=True,
        max_tokens=131072,
        context_length=1000000,
        input_price=0.03,
        output_price=0.13,
        cached_input_price=0.003,
    ),

    # --- Qwen3.6 series (April 2026) ---
    "qwen3.6-plus": ModelConfig(
        model_id="qwen3.6-plus",
        provider="alibaba",
        display_name="Qwen3.6 Plus",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.57,
        output_price=3.44,
    ),

    # --- DeepSeek V4 hosted on Alibaba Model Studio (international) ---
    # Used as the same-provider fallback family in the tier system.
    # Prices are DeepSeek list prices (deepseek-v4-pro is 75% off until
    # 2026-05-31 — list kept here for stable cost tracking).
    "deepseek-v4-pro": ModelConfig(
        model_id="deepseek-v4-pro",
        provider="alibaba",
        display_name="DeepSeek V4 Pro (Alibaba)",
        supports_vision=False,
        max_tokens=65536,
        context_length=163840,
        input_price=1.74,
        output_price=3.48,
        cached_input_price=0.0036,
    ),
    # Alibaba retires the bare "deepseek-v4-flash" id on 2026-10-10 (notice
    # id=2009); "-0731" is its named replacement. Key kept so slots/ledger match.
    "deepseek-v4-flash": ModelConfig(
        model_id="deepseek-v4-flash-0731",
        provider="alibaba",
        display_name="DeepSeek V4 Flash (Alibaba)",
        supports_vision=False,
        max_tokens=65536,
        context_length=163840,
        input_price=0.14,
        output_price=0.28,
        cached_input_price=0.0028,
    ),

    # DeepSeek V4.1 Flash 1017 on Alibaba (global workspace) — the LAST cell of
    # the V4.1 chain under LLM_CHAIN_V2 (agent_models.MODEL_CHAINS). The live key
    # accepted it on 2026-12-18 (max_tokens=60000). Alibaba does not validate the
    # output cap. Priced at the busy-hour rate (idle is half), migration 256.
    "alibaba-deepseek-v4.1-flash-1017": ModelConfig(
        model_id="deepseek-v4.1-flash-1017",
        provider="alibaba",
        display_name="DeepSeek V4.1 Flash 1017 (Alibaba)",
        supports_vision=False,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.30,
        output_price=1.20,
        cached_input_price=0.006,
    ),

    # Baseten-served DeepSeek V4 Flash 0731 — NOT in any chain since 2026-12-23
    # (Baseten retires it 2026-12-24 01:00 UTC; the flash slots head on OpenRouter).
    # Kept so past ledger rows still resolve to a name and a price. Echoes the
    # SAME "deepseek-v4-flash-0731" as Alibaba, so the ledger tells the two apart
    # by the response's provider_url (see registry_key_for). Baseten list price.
    "baseten-deepseek-v4-flash-0731": ModelConfig(
        model_id="deepseek-ai/DeepSeek-V4-Flash-0731",
        provider="baseten",
        display_name="DeepSeek V4 Flash 0731 (Baseten)",
        supports_vision=False,
        max_tokens=65536,
        context_length=163840,
        input_price=0.13,
        output_price=0.26,
        cached_input_price=0.028,
    ),

    # Baseten-served DeepSeek V4.1 Flash 1017 — the backup cell behind Wafer on
    # every V4.1 slot (agent_models._WAFER_V41*). Priced separately from 0731 (own
    # model_pricing row, migration 179). Baseten caps thinking at ~4096 tokens
    # unless reasoning.max_tokens is sent — see agent_models._reasoning_settings.
    "baseten-deepseek-v4.1-flash-1017": ModelConfig(
        model_id="deepseek-ai/DeepSeek-V4.1-Flash-1017",
        provider="baseten",
        display_name="DeepSeek V4.1 Flash 1017 (Baseten)",
        supports_vision=False,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.30,
        output_price=1.20,
        cached_input_price=0.007,
    ),

    # Wafer-served DeepSeek V4.1 Flash 1017 — the SAME weights as the Baseten
    # entry above. Head of every V4.1 slot — router, expanders,
    # artifact_analyzer, and since 2026-11-18 the aggregator and agent_writer
    # (agent_models._WAFER_V41*). Echoes
    # "DeepSeek-V4.1-Flash-1017", an exact model_id match here — see
    # registry_key_for. Wafer list price (pass.wafer.ai/v1/models, 2026-11-11).
    # Wafer runs this model with reasoning OFF unless an effort is sent — see
    # agent_models._reasoning_settings.
    "wafer-deepseek-v4.1-flash-1017": ModelConfig(
        model_id="DeepSeek-V4.1-Flash-1017",
        provider="wafer",
        display_name="DeepSeek V4.1 Flash 1017 (Wafer)",
        supports_vision=False,
        max_tokens=65536,
        context_length=1048576,
        input_price=0.13,
        output_price=0.50,
        cached_input_price=0.008,
    ),

    # --- Qwen3.5 series (February 2026) ---
    "qwen3.5-plus": ModelConfig(
        model_id="qwen3.5-plus",
        provider="alibaba",
        display_name="Qwen3.5 Plus",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.57,
        output_price=3.44,
        output_speed_tps=58.0,
    ),
    "qwen3.5-flash": ModelConfig(
        model_id="qwen3.5-flash",
        provider="alibaba",
        display_name="Qwen3.5 Flash",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.10,
        output_price=0.40,
        output_speed_tps=120.0,
    ),
    # Alias used by the v4 planner default (V4_PLANNER_DESIGN.md §4.2). Points
    # at the same Alibaba flash model as ``qwen3.5-flash``.
    "qwen3-flash": ModelConfig(
        model_id="qwen3.5-flash",
        provider="alibaba",
        display_name="Qwen3 Flash (alias of qwen3.5-flash)",
        supports_vision=True,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.10,
        output_price=0.40,
        output_speed_tps=120.0,
    ),

    # --- Qwen3 series ---
    "qwen3-max": ModelConfig(
        model_id="qwen3-max",
        provider="alibaba",
        display_name="Qwen3 Max",
        supports_vision=True,
        max_tokens=65536,
        context_length=262144,
        input_price=1.00,
        output_price=4.01,
        output_speed_tps=32.0,
    ),
    "qwen3-coder-plus": ModelConfig(
        model_id="qwen3-coder-plus",
        provider="alibaba",
        display_name="Qwen3 Coder Plus",
        supports_vision=False,
        max_tokens=65536,
        context_length=1000000,
        input_price=1.00,
        output_price=5.00,
        output_speed_tps=64.0,
    ),
    "qwen3-coder-flash": ModelConfig(
        model_id="qwen3-coder-flash",
        provider="alibaba",
        display_name="Qwen3 Coder Flash",
        supports_vision=False,
        max_tokens=65536,
        context_length=1000000,
        input_price=0.30,
        output_price=1.50,
        output_speed_tps=110.0,
    ),

    # --- Qwen3 Vision ---
    "qwen3-vl-plus": ModelConfig(
        model_id="qwen3-vl-plus",
        provider="alibaba",
        display_name="Qwen3 VL Plus",
        supports_vision=True,
        max_tokens=32768,
        context_length=262144,
        input_price=0.43,
        output_price=4.30,
    ),
    "qwen3-vl-flash": ModelConfig(
        model_id="qwen3-vl-flash",
        provider="alibaba",
        display_name="Qwen3 VL Flash",
        supports_vision=True,
        max_tokens=32768,
        context_length=262144,
        input_price=0.086,
        output_price=0.86,
    ),

    # --- Qwen reasoning ---
    "qwq-plus": ModelConfig(
        model_id="qwq-plus",
        provider="alibaba",
        display_name="QwQ Plus (Reasoning)",
        supports_vision=False,
        supports_temperature=False,
        max_tokens=8192,
        context_length=131072,
        input_price=0.80,
        output_price=2.40,
    ),
    "qvq-max": ModelConfig(
        model_id="qvq-max",
        provider="alibaba",
        display_name="QVQ Max (Vision Reasoning)",
        supports_vision=True,
        supports_temperature=False,
        max_tokens=8192,
        context_length=131072,
        input_price=1.20,
        output_price=4.80,
    ),

    # --- Qwen legacy / utility ---
    "qwen-plus": ModelConfig(
        model_id="qwen-plus",
        provider="alibaba",
        display_name="Qwen Plus",
        supports_vision=False,
        max_tokens=32768,
        context_length=1000000,
        input_price=0.69,
        output_price=6.88,
    ),
    "qwen-long": ModelConfig(
        model_id="qwen-long",
        provider="alibaba",
        display_name="Qwen Long (10M context)",
        supports_vision=False,
        max_tokens=32768,
        context_length=10000000,
        input_price=0.072,
        output_price=0.287,
    ),
    "qwen-vl-ocr": ModelConfig(
        model_id="qwen-vl-ocr",
        provider="alibaba",
        display_name="Qwen VL OCR",
        supports_vision=True,
        max_tokens=8192,
        context_length=38192,
        input_price=0.07,
        output_price=0.16,
    ),
}


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def get_model_config(model_name: str) -> ModelConfig:
    """
    Get configuration for a model by name or ID.

    Args:
        model_name: Short name (e.g., "gpt-5.4-mini") or full ID

    Returns:
        ModelConfig for the model

    Raises:
        ValueError: If model not found in registry
    """
    # Try direct lookup first
    if model_name in MODEL_REGISTRY:
        return MODEL_REGISTRY[model_name]

    # Try to find by model_id
    for config in MODEL_REGISTRY.values():
        if config.model_id == model_name:
            return config

    # Try partial match (for versioned model IDs)
    for name, config in MODEL_REGISTRY.items():
        if model_name.startswith(name) or config.model_id.startswith(model_name):
            return config

    raise ValueError(
        f"Model '{model_name}' not found in registry. "
        f"Available models: {list(MODEL_REGISTRY.keys())}"
    )


def registry_key_for(model_name: str, provider: Optional[str] = None) -> Optional[str]:
    """Registry key for a key OR an exact provider ``model_id`` echo.

    Responses carry the provider's model id (``deepseek-v4-flash-0731``,
    ``deepseek-ai/DeepSeek-V4.1-Flash-1017``), but model_pricing rows are keyed
    by registry key — this bridges the two for cost lookup. Exact matches only
    (no prefix guessing), so an unknown name stays unknown.

    ``provider`` disambiguates an echo two hosts share: Baseten answers
    ``deepseek-ai/DeepSeek-V4-Flash-0731`` with the same
    ``deepseek-v4-flash-0731`` Alibaba does. Without it the first registry match
    (Alibaba) wins.

    Exact ``model_id`` matches are tried before the Baseten bare-name rule, so
    Wafer's ``DeepSeek-V4.1-Flash-1017`` (its own exact model_id) resolves to
    the Wafer key rather than to the Baseten V4.1 entry whose path ends in the
    same name.
    """
    if model_name in MODEL_REGISTRY:
        return model_name
    first: Optional[str] = None
    bare = model_name.lower()
    rules = (
        lambda c: c.model_id == model_name,
        lambda c: c.provider == "baseten" and c.model_id.rsplit("/", 1)[-1].lower() == bare,
    )
    for matches in rules:
        for key, config in MODEL_REGISTRY.items():
            if matches(config):
                if provider is None or config.provider == provider:
                    return key
                first = first or key
    return first


def get_api_key(provider: str) -> str:
    """Get API key for a provider from settings."""
    key_map = {
        "openai": settings.OPENAI_API_KEY,
        "anthropic": settings.ANTHROPIC_API_KEY,
        "google": getattr(settings, "GOOGLE_API_KEY", ""),
        "deepseek": getattr(settings, "DEEPSEEK_API_KEY", ""),
        "minimax": getattr(settings, "MINIMAX_API_KEY", ""),
        # Chat/LLM agents use the "global" workspace key (dedicated MaaS
        # endpoint); embeddings keep ALIBABA_API_KEY (see embeddings.py). Falls
        # back to the non-global key when the global one is unset.
        "alibaba": getattr(settings, "ALIBABA_API_KEY_GLOBAL", "")
        or getattr(settings, "ALIBABA_API_KEY", ""),
        "openrouter": getattr(settings, "OPENROUTER_API_KEY", ""),
        "baseten": getattr(settings, "BASETEN_API_KEY", ""),
        "wafer": getattr(settings, "WAFER_API_KEY", ""),
    }
    return key_map.get(provider, "")


def create_model(model_name: str, model_settings: Any = None):
    """
    Create a Pydantic AI model instance with auto-configuration.

    Args:
        model_name: Model name from registry (e.g., "gpt-5.4-mini", "claude-sonnet-4-6")
        settings: Optional per-model ``ModelSettings`` baked onto the instance.
            pydantic_ai merges these (as the base layer) with any agent/run-level
            ``model_settings`` via ``merge_model_settings``. Used by the tier
            system to attach provider-specific reasoning controls per FallbackModel
            cell (see ``agents/utils/agent_models.py``).

    Returns:
        Pydantic AI Model instance (OpenAIChatModel, AnthropicModel, GoogleModel)

    Example:
        from pydantic_ai import Agent

        model = create_model("gpt-5.4-mini")
        agent = Agent(model)

        model = create_model("claude-sonnet-4-6")
        agent = Agent(model)

        model = create_model("deepseek-chat")
        agent = Agent(model)
    """
    config = get_model_config(model_name)
    api_key = get_api_key(config.provider)

    if not api_key:
        raise ValueError(f"API key not configured for provider: {config.provider}")

    if config.provider == "openai":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIChatModel(
            config.model_id,
            provider=OpenAIProvider(api_key=api_key),
            settings=model_settings,
        )

    elif config.provider == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
        return AnthropicModel(
            config.model_id,
            provider=AnthropicProvider(api_key=api_key),
            settings=model_settings,
        )

    elif config.provider == "google":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider
        return GoogleModel(
            config.model_id,
            provider=GoogleProvider(api_key=api_key),
            settings=model_settings,
        )

    elif config.provider == "deepseek":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.deepseek import DeepSeekProvider
        return OpenAIChatModel(
            config.model_id,
            provider=DeepSeekProvider(api_key=api_key),
            settings=model_settings,
        )

    elif config.provider == "minimax":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIChatModel(
            config.model_id,
            provider=OpenAIProvider(
                base_url="https://api.minimax.io/v1",
                api_key=api_key,
            ),
            settings=model_settings,
        )

    elif config.provider == "openrouter":
        import dataclasses
        from pydantic_ai.models.openrouter import OpenRouterModel
        from pydantic_ai.providers.openrouter import OpenRouterProvider

        provider = OpenRouterProvider(api_key=api_key)

        # OpenRouter routes each call to an underlying provider; many endpoints
        # 404 on tool_choice="required" ("No endpoints found that support the
        # provided 'tool_choice' value"). Disable forced tool_choice on the
        # model's OWN default profile (via dataclasses.replace) so its
        # json-schema transformer — InlineDefs, which inlines $defs/$ref that
        # several OR providers reject — is PRESERVED. (A bare OpenAIModelProfile
        # would drop that transformer.) Mirrors the Alibaba primary, which
        # already runs with forced tool_choice OFF.
        base_profile = provider.model_profile(config.model_id)
        if base_profile is None:
            from pydantic_ai.profiles.openai import OpenAIModelProfile
            base_profile = OpenAIModelProfile()
        profile = dataclasses.replace(
            base_profile, openai_supports_tool_choice_required=False,
        )

        return OpenRouterModel(
            config.model_id,
            provider=provider,
            settings=model_settings,
            profile=profile,
        )

    elif config.provider == "alibaba":
        from pydantic_ai.models.openai import OpenAIChatModel, OpenAIModelProfile
        from pydantic_ai.providers.openai import OpenAIProvider
        # Agents run against the "global" workspace MaaS endpoint (base + key are
        # paired: when the global key is active use the global base, else the
        # embeddings base). ``api_key`` already resolved global-first in
        # get_api_key(); embeddings.py has its own client on the old pair.
        base_url = (
            settings.ALIBABA_BASE_URL_GLOBAL
            if settings.ALIBABA_API_KEY_GLOBAL
            else settings.ALIBABA_BASE_URL
        ) or "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        return OpenAIChatModel(
            config.model_id,
            provider=OpenAIProvider(
                base_url=base_url,
                api_key=api_key,
            ),
            profile=OpenAIModelProfile(
                openai_supports_tool_choice_required=False,
            ),
            settings=model_settings,
        )

    elif config.provider == "baseten":
        from pydantic_ai.models.openai import OpenAIChatModel, OpenAIModelProfile
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIChatModel(
            config.model_id,
            provider=OpenAIProvider(
                base_url=settings.BASETEN_BASE_URL,
                api_key=api_key,
            ),
            # Same as the Alibaba cells: forced tool_choice OFF (structured
            # output still goes through the output tool).
            profile=OpenAIModelProfile(
                openai_supports_tool_choice_required=False,
            ),
            settings=model_settings,
        )

    elif config.provider == "wafer":
        from pydantic_ai.models.openai import OpenAIChatModel, OpenAIModelProfile
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIChatModel(
            config.model_id,
            provider=OpenAIProvider(
                base_url=settings.WAFER_BASE_URL,
                api_key=api_key,
            ),
            # Same as Baseten: forced tool_choice OFF (structured output still
            # goes through the output tool — verified on the aggregator A/B,
            # 2026-11-11).
            profile=OpenAIModelProfile(
                openai_supports_tool_choice_required=False,
            ),
            settings=model_settings,
        )

    else:
        raise ValueError(f"Unknown provider: {config.provider}")


def get_model_settings(model_name: str, temperature: Optional[float] = None):
    """
    Build Pydantic AI ModelSettings for a model, respecting its constraints.

    Args:
        model_name: Model name from registry
        temperature: Override temperature (ignored if model doesn't support it)

    Returns:
        ModelSettings dict suitable for Agent(model_settings=...) or agent.run(model_settings=...)
    """
    from pydantic_ai import ModelSettings

    config = get_model_config(model_name)
    settings_kwargs: Dict[str, Any] = {}

    if config.supports_temperature:
        temp = temperature if temperature is not None else config.default_temperature
        temp = max(config.temperature_range[0], min(temp, config.temperature_range[1]))
        settings_kwargs["temperature"] = temp
    elif config.fixed_temperature is not None:
        settings_kwargs["temperature"] = config.fixed_temperature

    settings_kwargs["max_tokens"] = config.max_tokens

    return ModelSettings(**settings_kwargs)


def list_models(provider: Optional[str] = None) -> Dict[str, ModelConfig]:
    """List all available models, optionally filtered by provider."""
    if provider:
        return {k: v for k, v in MODEL_REGISTRY.items() if v.provider == provider}
    return MODEL_REGISTRY


def get_default_model() -> str:
    """Get the default model from settings."""
    # Check if current model is in registry
    current = settings.OPENAI_MODEL
    try:
        get_model_config(current)
        return current
    except ValueError:
        # Fallback to gpt-5.4-mini
        return "gpt-5.4-mini"
