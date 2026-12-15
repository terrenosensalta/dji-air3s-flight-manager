"""Multi-channel notification service (In-App, Webhook/Telegram/Discord/Slack, and SMTP Email)."""

from __future__ import annotations

import mimetypes
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx

from app.config import settings


@dataclass
class NotificationDispatchResult:
    channel: str
    status: str  # "sent", "skipped", "failed"
    detail: str


def _maps_url(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None:
        return None
    return f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"


def _build_plain_summary(flight: dict[str, Any], finding: dict[str, Any]) -> str:
    maps_link = _maps_url(finding.get("lat"), finding.get("lon"))
    lines = [
        f"🚨 NOVEDAD DETECTADA [{finding.get('severity', 'media').upper()}]",
        f"Título: {finding.get('title')}",
        f"Categoría: {finding.get('category')}",
        f"Vuelo: #{flight.get('id')} — {flight.get('title')} ({flight.get('aircraft_model', 'DJI Air 3S')})",
        f"Fecha vuelo: {flight.get('start_time') or 'N/D'}",
        f"Descripción: {finding.get('description') or 'Sin descripción'}",
    ]
    if finding.get("lat") is not None and finding.get("lon") is not None:
        lines.append(f"Coordenadas: {finding['lat']:.6f}, {finding['lon']:.6f}")
        if maps_link:
            lines.append(f"Mapa: {maps_link}")
    imgs = finding.get("images") or []
    lines.append(f"Imágenes aéreas adjuntas: {len(imgs)}")
    return "\n".join(lines)


def send_webhook_notification(
    flight: dict[str, Any],
    finding: dict[str, Any],
    webhook_url: str | None = None,
) -> NotificationDispatchResult:
    url = (webhook_url or settings.webhook_url or "").strip()
    if not url:
        return NotificationDispatchResult(
            channel="webhook",
            status="skipped",
            detail="WEBHOOK_URL no configurada.",
        )

    summary = _build_plain_summary(flight, finding)
    payload: dict[str, Any]

    # Auto-adapt payload format for Discord / Slack / generic JSON webhook (n8n, Make, custom)
    if "discord.com/api/webhooks" in url:
        payload = {"content": summary}
    elif "hooks.slack.com" in url:
        payload = {"text": summary}
    else:
        payload = {
            "event": "finding_detected",
            "message": summary,
            "flight": {
                "id": flight.get("id"),
                "title": flight.get("title"),
                "aircraft": flight.get("aircraft_model"),
                "controller": flight.get("rc_model"),
                "start_time": flight.get("start_time"),
                "kp_index": flight.get("kp_index"),
            },
            "finding": {
                "id": finding.get("id"),
                "title": finding.get("title"),
                "category": finding.get("category"),
                "severity": finding.get("severity"),
                "description": finding.get("description"),
                "lat": finding.get("lat"),
                "lon": finding.get("lon"),
                "maps_url": _maps_url(finding.get("lat"), finding.get("lon")),
                "images_count": len(finding.get("images") or []),
            },
        }

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
        return NotificationDispatchResult(
            channel="webhook",
            status="sent",
            detail=f"Webhook enviado correctamente (HTTP {resp.status_code}).",
        )
    except Exception as exc:
        return NotificationDispatchResult(
            channel="webhook",
            status="failed",
            detail=f"Error al enviar webhook: {exc}",
        )


def send_telegram_notification(
    flight: dict[str, Any],
    finding: dict[str, Any],
    image_paths: list[Path] | None = None,
) -> NotificationDispatchResult:
    token = settings.telegram_bot_token.strip()
    chat_id = settings.telegram_chat_id.strip()
    if not token or not chat_id:
        return NotificationDispatchResult(
            channel="telegram",
            status="skipped",
            detail="TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID no configurados.",
        )

    summary = _build_plain_summary(flight, finding)
    try:
        with httpx.Client(timeout=15.0) as client:
            if image_paths and image_paths[0].exists():
                with image_paths[0].open("rb") as fh:
                    resp = client.post(
                        f"https://api.telegram.org/bot{token}/sendPhoto",
                        data={"chat_id": chat_id, "caption": summary[:1024]},
                        files={"photo": (image_paths[0].name, fh)},
                    )
            else:
                resp = client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": summary},
                )
            resp.raise_for_status()
        return NotificationDispatchResult(
            channel="telegram",
            status="sent",
            detail="Notificación enviada a Telegram.",
        )
    except Exception as exc:
        return NotificationDispatchResult(
            channel="telegram",
            status="failed",
            detail=f"Error al enviar a Telegram: {exc}",
        )


def send_email_notification(
    flight: dict[str, Any],
    finding: dict[str, Any],
    image_paths: list[Path] | None = None,
) -> NotificationDispatchResult:
    if not (settings.smtp_host and settings.smtp_to):
        return NotificationDispatchResult(
            channel="email",
            status="skipped",
            detail="SMTP_HOST o SMTP_TO no configurados.",
        )

    msg = EmailMessage()
    msg["Subject"] = (
        f"[DJI Air 3S] Novedad ({finding.get('severity', 'media').upper()}): "
        f"{finding.get('title')}"
    )
    msg["From"] = settings.smtp_from or settings.smtp_user or "dji-flight-manager@localhost"
    msg["To"] = settings.smtp_to

    plain = _build_plain_summary(flight, finding)
    msg.set_content(plain)

    maps_link = _maps_url(finding.get("lat"), finding.get("lon"))
    maps_html = (
        f'<p><strong>Ubicación GPS:</strong> '
        f'<a href="{maps_link}">{finding["lat"]:.6f}, {finding["lon"]:.6f} (Ver en Google Maps)</a></p>'
        if maps_link
        else ""
    )
    html = f"""
    <html>
      <body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1e293b;">
        <div style="max-width: 640px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;">
          <div style="background: #0f172a; color: #f8fafc; padding: 16px 20px;">
            <h2 style="margin: 0; font-size: 18px;">Alerta de Novedad — DJI Air 3S &amp; RC 2</h2>
            <p style="margin: 4px 0 0; font-size: 13px; color: #94a3b8;">
              Severidad: <strong>{str(finding.get('severity', 'media')).upper()}</strong> ·
              Categoría: {finding.get('category', 'General')}
            </p>
          </div>
          <div style="padding: 20px;">
            <h3 style="margin-top: 0;">{finding.get('title')}</h3>
            <p>{finding.get('description') or 'Sin descripción adicional.'}</p>
            <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 16px 0;" />
            <p><strong>Vuelo:</strong> #{flight.get('id')} — {flight.get('title')}</p>
            <p><strong>Equipo:</strong> {flight.get('aircraft_model', 'DJI Air 3S')} + {flight.get('rc_model', 'DJI RC 2')}</p>
            <p><strong>Fecha / Hora:</strong> {flight.get('start_time') or 'N/D'}</p>
            <p><strong>Índice KP:</strong> {flight.get('kp_index') if flight.get('kp_index') is not None else 'N/D'}</p>
            {maps_html}
          </div>
        </div>
      </body>
    </html>
    """
    msg.add_alternative(html, subtype="html")

    for img_path in image_paths or []:
        if not img_path.exists():
            continue
        mime_type, _ = mimetypes.guess_type(img_path.name)
        maintype, subtype = (mime_type or "image/jpeg").split("/", 1)
        msg.add_attachment(
            img_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=img_path.name,
        )

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return NotificationDispatchResult(
            channel="email",
            status="sent",
            detail=f"Correo enviado a {settings.smtp_to} con {len(image_paths or [])} imagen(es).",
        )
    except Exception as exc:
        return NotificationDispatchResult(
            channel="email",
            status="failed",
            detail=f"Error SMTP: {exc}",
        )


def dispatch_finding_notifications(
    flight: dict[str, Any],
    finding: dict[str, Any],
    image_paths: list[Path] | None = None,
) -> list[NotificationDispatchResult]:
    """Dispatch notifications across all configured external channels."""
    results: list[NotificationDispatchResult] = [
        NotificationDispatchResult(
            channel="in_app",
            status="sent",
            detail="Novedad registrada y destacada en el panel de alertas.",
        )
    ]

    if settings.webhook_url:
        results.append(send_webhook_notification(flight, finding))
    if settings.telegram_bot_token and settings.telegram_chat_id:
        results.append(send_telegram_notification(flight, finding, image_paths=image_paths))
    if settings.smtp_host and settings.smtp_to:
        results.append(send_email_notification(flight, finding, image_paths=image_paths))

    return results
