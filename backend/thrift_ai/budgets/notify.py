"""Sending alerts by email (Resend, plus a local test inbox), Slack and Microsoft Teams.

Credentials and webhook links are secrets, so they come from settings (.env), never from
the database. Budgets only store email addresses and the *names* of Slack/Teams channels.
"""

from __future__ import annotations

import asyncio
import html
import logging
import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import parseaddr

import httpx

from thrift_ai.config import Settings

log = logging.getLogger("thrift_ai.alerts")

RESEND_URL = "https://api.resend.com/emails"
SEND_TIMEOUT_SECONDS = 10.0


def parse_named_links(value: str) -> dict[str, str]:
    """"eng=https://a,marketing=https://b" -> {"eng": "https://a", "marketing": "https://b"}."""
    links: dict[str, str] = {}
    for part in (value or "").split(","):
        name, sep, url = part.strip().partition("=")
        name, url = name.strip(), url.strip()
        if sep and name and url.startswith(("https://", "http://")):
            links[name] = url
        elif part.strip():
            log.warning("Ignoring a webhook setting that isn't name=https://...: %r", name or part[:20])
    return links


def parse_emails(value: str) -> list[str]:
    return [e for e in (p.strip() for p in (value or "").split(",")) if is_email(e)]


def is_email(value: str) -> bool:
    _, address = parseaddr(value)
    local, at, domain = address.partition("@")
    return bool(at and local and "." in domain and address == value.strip() and " " not in value)


@dataclass
class AlertMessage:
    title: str              # e.g. "Team cx has used 80% of its monthly budget"
    summary: str            # one or two plain sentences
    facts: list[tuple[str, str]] = field(default_factory=list)
    level: str = "warning"  # "info", "warning" or "critical"
    link: str | None = None

    @property
    def subject(self) -> str:
        return f"[Thrift AI] {self.title}"

    def text(self) -> str:
        lines = [self.title, "", self.summary, ""]
        lines += [f"{label}: {value}" for label, value in self.facts]
        if self.link:
            lines += ["", f"Open the dashboard: {self.link}"]
        return "\n".join(lines)

    def html(self) -> str:
        colour = {"critical": "#ff5a6e", "warning": "#ffb238"}.get(self.level, "#a13bff")
        rows = "".join(
            f'<tr><td style="padding:4px 16px 4px 0;color:#6b5a8a">{html.escape(k)}</td>'
            f'<td style="padding:4px 0;font-weight:600">{html.escape(v)}</td></tr>'
            for k, v in self.facts
        )
        button = (
            f'<p style="margin-top:20px"><a href="{html.escape(self.link)}" style="background:#ff2db4;color:#fff;'
            f'padding:10px 18px;border-radius:999px;text-decoration:none">Open the dashboard</a></p>'
            if self.link else ""
        )
        return (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:560px">'
            f'<div style="border-left:4px solid {colour};padding-left:14px">'
            f'<h2 style="margin:0 0 8px">{html.escape(self.title)}</h2>'
            f'<p style="margin:0">{html.escape(self.summary)}</p></div>'
            f'<table style="margin-top:16px;border-collapse:collapse">{rows}</table>{button}'
            '<p style="margin-top:24px;color:#8a72b3;font-size:12px">Sent by Thrift AI budgets and alerts.</p></div>'
        )

    def slack_payload(self) -> dict:
        icon = {"critical": ":rotating_light:", "warning": ":warning:"}.get(self.level, ":information_source:")
        facts = "\n".join(f"*{k}:* {v}" for k, v in self.facts)
        blocks: list[dict] = [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"{icon} *{self.title}*\n{self.summary}"}},
        ]
        if facts:
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": facts}})
        if self.link:
            blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"<{self.link}|Open the Thrift AI dashboard>"}]})
        return {"text": f"{self.title}. {self.summary}", "blocks": blocks}

    def teams_payload(self) -> dict:
        """An Adaptive Card, the format Teams Workflows webhooks expect."""
        colour = {"critical": "Attention", "warning": "Warning"}.get(self.level, "Accent")
        card: dict = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [
                {"type": "TextBlock", "text": self.title, "weight": "Bolder", "size": "Medium", "color": colour, "wrap": True},
                {"type": "TextBlock", "text": self.summary, "wrap": True},
                {"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in self.facts]},
            ],
        }
        if self.link:
            card["actions"] = [{"type": "Action.OpenUrl", "title": "Open the dashboard", "url": self.link}]
        return {
            "type": "message",
            "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}],
        }


class Notifier:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self.http = http
        self.settings = settings
        self.slack = parse_named_links(settings.slack_webhooks)
        self.teams = parse_named_links(settings.teams_webhooks)

    @property
    def email_configured(self) -> bool:
        return bool(self.settings.resend_api_key or self.settings.smtp_host)

    async def send(
        self, message: AlertMessage, *, emails: list[str], slack: list[str], teams: list[str]
    ) -> dict[str, str]:
        """Sends to every destination at once. Returns what happened per destination;
        a failure in one never stops the others."""
        jobs: dict[str, asyncio.Future | asyncio.Task] = {}
        if emails:
            if self.settings.resend_api_key:
                for address in emails:
                    jobs[f"email:{address}"] = asyncio.ensure_future(self._resend(message, address))
            if self.settings.smtp_host:
                jobs["email:test-inbox"] = asyncio.ensure_future(self._smtp(message, emails))
        for name in slack:
            jobs[f"slack:{name}"] = asyncio.ensure_future(self._webhook(self.slack.get(name), message.slack_payload()))
        for name in teams:
            jobs[f"teams:{name}"] = asyncio.ensure_future(self._webhook(self.teams.get(name), message.teams_payload()))

        results: dict[str, str] = {}
        if emails and not self.email_configured:
            results["email"] = "not set up (add THRIFT_RESEND_API_KEY to .env)"
        for key, job in jobs.items():
            try:
                results[key] = await job
            except Exception as exc:  # noqa: BLE001 - report every failure, keep going
                # Only the error's kind: its text can contain a webhook link, which is a secret.
                log.warning("Alert to %s failed: %s", key, type(exc).__name__)
                results[key] = f"failed: couldn't connect ({type(exc).__name__})"
        return results

    async def _resend(self, message: AlertMessage, address: str) -> str:
        response = await self.http.post(
            RESEND_URL,
            headers={"authorization": f"Bearer {self.settings.resend_api_key}"},
            json={
                "from": self.settings.alert_email_from,
                "to": [address],
                "subject": message.subject,
                "html": message.html(),
                "text": message.text(),
            },
            timeout=SEND_TIMEOUT_SECONDS,
        )
        if response.status_code < 300:
            return "sent"
        try:
            detail = response.json().get("message") or response.text
        except ValueError:
            detail = response.text
        return f"failed: Resend said {response.status_code}: {detail}"[:300]

    async def _smtp(self, message: AlertMessage, emails: list[str]) -> str:
        email = EmailMessage()
        email["Subject"] = message.subject
        email["From"] = self.settings.alert_email_from
        email["To"] = ", ".join(emails)
        email.set_content(message.text())
        email.add_alternative(message.html(), subtype="html")

        def deliver() -> None:
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=SEND_TIMEOUT_SECONDS) as smtp:
                smtp.send_message(email)

        await asyncio.to_thread(deliver)
        return "sent"

    async def _webhook(self, url: str | None, payload: dict) -> str:
        if not url:
            return "failed: no webhook with that name in .env"
        response = await self.http.post(url, json=payload, timeout=SEND_TIMEOUT_SECONDS)
        if response.status_code < 300:
            return "sent"
        return f"failed: webhook answered {response.status_code}"
