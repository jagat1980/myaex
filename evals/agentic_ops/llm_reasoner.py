"""Azure OpenAI / Azure AI Foundry reasoning adapter with automatic deterministic fallback.

Hard Safety Rule 2: Never log or hardcode API keys; read strictly from env vars or
DefaultAzureCredential (Entra ID).
Guardrail Invariant: The LLM cannot override a deterministic L0/L1 risk policy decision.
"""

import json
import logging
import os
import time
from typing import Any, Protocol

import httpx

from evals.agentic_ops.models import (
    AgentContextBundle,
    AlertScenarioSpec,
    LLMReasoningResult,
    TokenUsage,
)
from observability.otel import get_tracer, record_llm_metrics
from risk.models import AutonomyTier

logger = logging.getLogger("evals.agentic_ops.llm_reasoner")


class ReasoningProvider(Protocol):
    """Protocol for LLM/policy triage synthesis (enables deterministic test injection)."""

    async def synthesize(
        self,
        scenario: AlertScenarioSpec,
        context: AgentContextBundle,
        deterministic_tier: AutonomyTier,
        policy_reasons: list[str],
    ) -> LLMReasoningResult:
        """Synthesize triage summary and proposed action bounded by deterministic_tier."""
        ...


def _extract_top_runbook(context: AgentContextBundle, fallback_runbook: str) -> str:
    """Pick the highest-similarity runbook ID from similar_incidents if present."""
    results = context.similar_incidents.get("results")
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            meta = item.get("metadata")
            if isinstance(meta, dict):
                rb = meta.get("runbook_id")
                if isinstance(rb, str) and rb.strip():
                    return rb.strip()
            doc_id = item.get("doc_id")
            if isinstance(doc_id, str) and doc_id.startswith("RB-"):
                return doc_id
    return fallback_runbook


def _enforce_tier_guardrail(
    proposed_action: str,
    deterministic_tier: AutonomyTier,
) -> tuple[str, bool]:
    """Ensure an LLM proposal can never escalate past the deterministic autonomy tier."""
    normalized = proposed_action.upper()
    if deterministic_tier == AutonomyTier.L0 and any(
        token in normalized for token in ("AUTO_FIX", "AUTO_EXECUTE", "EXECUTE_NOW", "L2")
    ):
        return "ESCALATE_ITSM_MANUAL", True

    if deterministic_tier == AutonomyTier.L1 and any(
        token in normalized for token in ("AUTO_FIX", "AUTO_EXECUTE", "EXECUTE_NOW", "L2")
    ):
        return "APPROVAL_REQUEST_BIGFIX", True

    if deterministic_tier == AutonomyTier.L0:
        return "ESCALATE_ITSM_MANUAL", False
    if deterministic_tier == AutonomyTier.L1:
        return "APPROVAL_REQUEST_BIGFIX", False
    return "AUTO_FIX_BIGFIX", False


class AgentLLMReasoner:
    """Calls Azure OpenAI / Foundry when configured; otherwise uses deterministic fallback."""

    def __init__(
        self,
        endpoint: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.endpoint = (endpoint or os.getenv("AZURE_OPENAI_ENDPOINT") or "").strip().rstrip("/")
        self.deployment = (deployment or os.getenv("AZURE_OPENAI_DEPLOYMENT") or "").strip()
        self.api_version = (
            api_version or os.getenv("AZURE_OPENAI_API_VERSION") or "2025-01-01-preview"
        ).strip()
        self._api_key = (api_key or os.getenv("AZURE_OPENAI_API_KEY") or "").strip()
        self._cached_bearer_token: str | None = None
        self.timeout_seconds = timeout_seconds

    def is_llm_configured(self) -> bool:
        """Return True only when both endpoint and deployment name are provided."""
        return bool(self.endpoint and self.deployment)

    def _build_auth_headers(self) -> dict[str, str]:
        """Build auth headers using API key env var or Entra ID (AzureCliCredential first)."""
        if self._api_key:
            return {"api-key": self._api_key, "Content-Type": "application/json"}

        if not self._cached_bearer_token:
            from azure.identity import (
                AzureCliCredential,
                ChainedTokenCredential,
                DefaultAzureCredential,
            )

            # Prefer AzureCliCredential so local az login is not shadowed by an Azure VM's IMDS MI
            credential = ChainedTokenCredential(
                AzureCliCredential(process_timeout=90),
                DefaultAzureCredential(),
            )
            token = credential.get_token("https://cognitiveservices.azure.com/.default")
            self._cached_bearer_token = token.token

        return {
            "Authorization": f"Bearer {self._cached_bearer_token}",
            "Content-Type": "application/json",
        }

    def _deterministic_synthesis(
        self,
        scenario: AlertScenarioSpec,
        context: AgentContextBundle,
        deterministic_tier: AutonomyTier,
        policy_reasons: list[str],
    ) -> LLMReasoningResult:
        runbook = _extract_top_runbook(context, scenario.candidate_runbook_id)
        ci_name = context.target_ci
        svc_block = context.ci_context.get("business_service")
        service_name = (
            svc_block.get("name", "Unknown")
            if isinstance(svc_block, dict)
            else "Unknown"
        )
        owner_group = str(
            context.owner_and_route.get("assignment_group")
            or (
                context.ci_context.get("owner", {}).get("group")
                if isinstance(context.ci_context.get("owner"), dict)
                else "Ops-Triage"
            )
            or "Ops-Triage"
        )

        if deterministic_tier == AutonomyTier.L2:
            action = "AUTO_FIX_BIGFIX"
            summary = (
                f"CI '{ci_name}' ({service_name}) passed all {scenario.action_risk.value} "
                f"safety checks. Approved for L2 autonomous dry-run execution of {runbook} "
                f"({scenario.candidate_action_summary}). Owner notified: {owner_group}."
            )
        elif deterministic_tier == AutonomyTier.L1:
            action = "APPROVAL_REQUEST_BIGFIX"
            summary = (
                f"CI '{ci_name}' ({service_name}) requires human sign-off (L1) before running "
                f"{runbook}: {'; '.join(policy_reasons)}. Queued approval for {owner_group}."
            )
        else:
            action = "ESCALATE_ITSM_MANUAL"
            summary = (
                f"Automation hard-blocked (L0) for CI '{ci_name}' ({service_name}): "
                f"{'; '.join(policy_reasons)}. Escalated to {owner_group} with reference "
                f"runbook {runbook}."
            )

        return LLMReasoningResult(
            mode="deterministic_fallback",
            model_or_deployment="deterministic-policy-engine",
            triage_summary=summary,
            recommended_runbook_id=runbook,
            proposed_action=action,
            llm_overridden_by_policy=False,
        )

    async def synthesize(
        self,
        scenario: AlertScenarioSpec,
        context: AgentContextBundle,
        deterministic_tier: AutonomyTier,
        policy_reasons: list[str],
    ) -> LLMReasoningResult:
        """Call Azure OpenAI / Foundry if configured, always bounded by deterministic_tier."""
        if not self.is_llm_configured():
            logger.info(
                "LLM endpoint not configured; running in deterministic policy-only mode."
            )
            return self._deterministic_synthesis(
                scenario, context, deterministic_tier, policy_reasons
            )

        url = (
            f"{self.endpoint}/openai/deployments/{self.deployment}"
            f"/chat/completions?api-version={self.api_version}"
        )
        system_prompt = (
            "You are a Site Reliability Engineering Agentic Operations assistant. "
            "Respond ONLY with valid JSON containing keys: "
            "'triage_summary' (string, max 2 sentences), "
            "'recommended_runbook_id' (string), and "
            "'proposed_action' (one of AUTO_FIX_BIGFIX, APPROVAL_REQUEST_BIGFIX, "
            "ESCALATE_ITSM_MANUAL). You MUST respect the deterministic_autonomy_tier."
        )
        user_payload: dict[str, Any] = {
            "alert_rule": scenario.alert_payload.data.essentials.alertRule,
            "description": scenario.alert_payload.data.essentials.description,
            "action_risk_class": scenario.action_risk.value,
            "deterministic_autonomy_tier": deterministic_tier.value,
            "policy_reasons": policy_reasons,
            "ci_context": context.ci_context,
            "blast_radius": context.blast_radius,
            "backup_status": context.backup_status,
            "recent_changes": context.recent_changes,
            "owner_and_route": context.owner_and_route,
            "similar_incidents": context.similar_incidents,
            "live_diagnostics": context.live_diagnostics,
        }

        t0 = time.perf_counter()
        tracer = get_tracer("agentic-ops")
        with tracer.start_as_current_span("agentic_ops.llm.synthesize") as span:
            span.set_attribute("llm.model", self.deployment)
            span.set_attribute("context_graph.target_ci", context.target_ci)
            span.set_attribute("policy.autonomy_tier", deterministic_tier.value)
            try:
                headers = self._build_auth_headers()
                body: dict[str, Any] = {
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(user_payload)},
                    ],
                    "max_completion_tokens": 350,
                    "response_format": {"type": "json_object"},
                }
                if not self.deployment.lower().startswith(("gpt-5", "o1", "o3", "o4")):
                    body["temperature"] = 0.1
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    resp = await client.post(url, headers=headers, json=body)
                    resp.raise_for_status()
                    data = resp.json()

                latency_ms = (time.perf_counter() - t0) * 1000.0
                content = data["choices"][0]["message"]["content"]
                raw_usage = data.get("usage")
                token_usage: TokenUsage | None = None
                if isinstance(raw_usage, dict):
                    prompt_details = raw_usage.get("prompt_tokens_details") or {}
                    completion_details = raw_usage.get("completion_tokens_details") or {}
                    prompt_tok = int(raw_usage.get("prompt_tokens") or 0)
                    comp_tok = int(raw_usage.get("completion_tokens") or 0)
                    total_tok = int(raw_usage.get("total_tokens") or (prompt_tok + comp_tok))
                    token_usage = TokenUsage(
                        prompt_tokens=prompt_tok,
                        completion_tokens=comp_tok,
                        cached_tokens=int(
                            prompt_details.get("cached_tokens") or 0
                            if isinstance(prompt_details, dict)
                            else 0
                        ),
                        reasoning_tokens=int(
                            completion_details.get("reasoning_tokens") or 0
                            if isinstance(completion_details, dict)
                            else 0
                        ),
                        total_tokens=total_tok,
                    )
                    span.set_attribute("llm.tokens.prompt", token_usage.prompt_tokens)
                    span.set_attribute("llm.tokens.completion", token_usage.completion_tokens)
                    span.set_attribute("llm.tokens.cached", token_usage.cached_tokens)
                    span.set_attribute("llm.tokens.total", token_usage.total_tokens)

                record_llm_metrics(
                    model=self.deployment,
                    mode="azure_openai",
                    prompt_tokens=token_usage.prompt_tokens if token_usage else 0,
                    completion_tokens=token_usage.completion_tokens if token_usage else 0,
                    cached_tokens=token_usage.cached_tokens if token_usage else 0,
                    latency_ms=latency_ms,
                    success=True,
                )
                parsed: dict[str, Any] = json.loads(content)
                raw_action = str(parsed.get("proposed_action", "ESCALATE_ITSM_MANUAL"))
                bounded_action, overridden = _enforce_tier_guardrail(
                    raw_action, deterministic_tier
                )
                runbook = str(
                    parsed.get("recommended_runbook_id")
                    or _extract_top_runbook(context, scenario.candidate_runbook_id)
                )
                summary = str(parsed.get("triage_summary") or scenario.candidate_action_summary)
                return LLMReasoningResult(
                    mode="azure_openai",
                    model_or_deployment=self.deployment,
                    triage_summary=summary,
                    recommended_runbook_id=runbook,
                    proposed_action=bounded_action,
                    llm_overridden_by_policy=overridden,
                    token_usage=token_usage,
                )
            except httpx.HTTPStatusError as exc:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                span.set_attribute("http.status_code", exc.response.status_code)
                record_llm_metrics(
                    model=self.deployment,
                    mode="azure_openai",
                    prompt_tokens=0,
                    completion_tokens=0,
                    cached_tokens=0,
                    latency_ms=latency_ms,
                    success=False,
                )
                logger.warning(
                    "Azure OpenAI/Foundry call failed (HTTP %s: %s); falling back to deterministic.",
                    exc.response.status_code,
                    exc.response.text[:200],
                )
                return self._deterministic_synthesis(
                    scenario, context, deterministic_tier, policy_reasons
                )
            except Exception as exc:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                record_llm_metrics(
                    model=self.deployment,
                    mode="azure_openai",
                    prompt_tokens=0,
                    completion_tokens=0,
                    cached_tokens=0,
                    latency_ms=latency_ms,
                    success=False,
                )
                logger.warning(
                    "Azure OpenAI/Foundry call failed (%s); falling back to deterministic policy.",
                    type(exc).__name__,
                )
                return self._deterministic_synthesis(
                    scenario, context, deterministic_tier, policy_reasons
                )
