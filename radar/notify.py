"""Step 6 and final message: alert emails (plain text) and run summary.

Shadow mode: emails are only written to the run folder.
Live mode: two separate emails (Stella, then Uriel), never any other recipient.
Email and alert text stays in French, like the production agent: the readers are French speakers.
"""
from __future__ import annotations

import logging
import smtplib
from email.utils import formatdate, make_msgid
import ssl
from datetime import datetime
from email.message import EmailMessage

from . import config as C
from .util import TZ, fr_range, fr_weekend

log = logging.getLogger("radar.notify")


def _top(docs: dict[str, dict], ids: list[str], n: int = 10) -> list[dict]:
    return sorted((docs[i] for i in ids), key=lambda d: (-(d.get("pct") or 0), d.get("price") or 0))[:n]


def flight_block(d: dict, with_source: bool = False) -> str:
    lines = [f"{d['originCity']} → {d['destCity']}, {d['country']} : {d['price']} $ aller-retour "
             f"(habituel {d['usual']} $, −{d['pct']} %)",
             f"{fr_range(d['depart'], d['ret']).capitalize()} · {d.get('airline') or 'compagnie à confirmer'}, {d.get('stops', '')}"]
    if d.get("note"):
        lines.append(d["note"])
    if with_source and d.get("source") not in (None, "", "Explorer"):
        lines.append(f"Repérée par {d['source']}.")
    lines.append(d["url"])
    return "\n".join(lines)


def hotel_block(h: dict) -> str:
    stars = {1: "une", 2: "deux", 3: "trois", 4: "quatre", 5: "cinq"}.get(h.get("stars"))
    rating = f"{h['rating']}".replace(".", ",") if h.get("rating") is not None else ""
    extra = [f"note {rating} ({h.get('reviews', '')} avis)"] if rating else []
    if stars:
        extra.append(f"hôtel {stars} étoile{'s' if h['stars'] > 1 else ''}")
    lines = [f"{h['name']}, {h['city']} ({h.get('province', '')}) : {h['price']} $ la nuit "
             f"(habituel {h['usual']} $, −{h['pct']} %)",
             fr_weekend(h["checkin"], h["checkout"], h.get("nights", 2)).capitalize() +
             (" · " + " · ".join(extra) if extra else "")]
    if h.get("note"):
        lines.append(h["note"])
    lines.append(h["url"])
    return "\n".join(lines)


def _sections(deals, f_ids, hotels, h_ids, with_source=False) -> list[str]:
    out = []
    if f_ids:
        out.append("VOLS\n\n" + "\n\n".join(flight_block(d, with_source) for d in _top(deals, f_ids)))
        if len(f_ids) > 10:
            out[-1] += f"\n\n… et {len(f_ids) - 10} autres vols sur la page."
    if h_ids:
        out.append("HÔTELS AU CANADA\n\n" + "\n\n".join(hotel_block(h) for h in _top(hotels, h_ids)))
        if len(h_ids) > 10:
            out[-1] += f"\n\n… et {len(h_ids) - 10} autres hôtels sur la page."
    return out


def _time(now: datetime) -> str:
    t = now.astimezone(TZ)
    return f"Prix relevés à {t.hour} h {t.minute:02d} (heure de Montréal). Vérifie le prix final avant de payer."


def subject(nf: int, nh: int) -> str:
    n = nf + nh
    parts = [f"{nf} vol{'s' if nf > 1 else ''}"] if nf else []
    if nh:
        parts.append(f"{nh} hôtel{'s' if nh > 1 else ''} en rabais")
    return f"Radar Vols Montréal : {n} nouvelle{'s' if n > 1 else ''} aubaine{'s' if n > 1 else ''} ({' et '.join(parts)})"


def to_check_lines(items: list[dict]) -> str:
    return "\n".join(f"- {x['origin']} → {x['destCity']} ({x['dest']}) {x['depart']} / {x['ret']} : "
                     f"{x['price']} $ lu sur Google Flights (annoncé {x['announced']} $ par {x['source']}), "
                     f"sans tendance confirmée. {x['url']}" for x in items)


def emails(deals, f_ids, hotels, h_ids, now: datetime, to_check: list[dict], expired: tuple[int, int],
           publish_problem: str = "") -> list[tuple[str, str, str]]:
    """[(recipient, subject, body)], or nothing when there is no new deal."""
    if not f_ids and not h_ids:
        return []
    head = "Voici les nouvelles aubaines repérées par le Radar."
    body = [head, *_sections(deals, f_ids, hotels, h_ids),
            f"Toutes les aubaines en cours : {C.SITE_URL} (onglets Vols et Hôtels, les nouveautés en premier)"]
    stella = "\n\n".join(body + [_time(now),
                                 "Envoyé automatiquement par l'agent Radar Vols d'Uriel. "
                                 "Réponds à ce courriel pour ne plus recevoir ces alertes."])
    extra = []
    if to_check:
        extra.append("À VÉRIFIER\n" + to_check_lines(to_check))
    if any(expired):
        extra.append(f"Expirées : {expired[0]} vols, {expired[1]} hôtels")
    if publish_problem:
        extra.append(f"Page publique non mise à jour : {publish_problem}.")
    uriel = "\n\n".join(body + extra + [_time(now)])
    subj = subject(len(f_ids), len(h_ids))
    return [(C.EMAIL_STELLA, subj, stella), (C.EMAIL_URIEL, subj, uriel)]


def _deliver(settings, msg: EmailMessage) -> None:
    """Send one message: SSL on the configured port (465), then STARTTLS on 587 if Gmail
    drops the SSL connection. A drop after the message was accepted counts as sent."""
    ctx = ssl.create_default_context()
    errors = []
    for how, port in (("ssl", settings.smtp_port), ("starttls", 587)):
        sent, stage = False, "connect"
        try:
            if how == "ssl":
                s = smtplib.SMTP_SSL(settings.smtp_host, port, context=ctx, timeout=60)
            else:
                s = smtplib.SMTP(settings.smtp_host, port, timeout=60)
                s.ehlo()
                s.starttls(context=ctx)
                s.ehlo()
            try:
                stage = "login"
                s.login(settings.smtp_user, settings.smtp_password)
                stage = "send"
                refused = s.send_message(msg)
                sent = True
                if refused:
                    raise smtplib.SMTPRecipientsRefused(refused)
            finally:
                try:
                    s.quit()
                except Exception:
                    pass                                  # closing failed: the message is already sent
            return
        except (smtplib.SMTPException, OSError) as e:
            if sent:
                return
            detail = str(e).replace(settings.smtp_password or "\0", "***")[:160]
            errors.append(f"{how}:{port} at {stage}: {type(e).__name__} {detail}".strip())
            log.warning("email to %s: %s", msg["To"], errors[-1])
    raise RuntimeError("; ".join(errors))


def _deliver_brevo(settings, to: str, subj: str, body: str) -> None:
    """Send one email through Brevo's HTTPS API (for networks that drop SMTP)."""
    import httpx
    r = httpx.post("https://api.brevo.com/v3/smtp/email", timeout=60,
                   headers={"api-key": settings.brevo_api_key, "accept": "application/json"},
                   json={"sender": {"name": "Radar Vols Montréal", "email": settings.email_from},
                         "to": [{"email": to}], "subject": subj, "textContent": body})
    if r.status_code >= 300:
        raise RuntimeError(f"brevo HTTP {r.status_code}: {r.text[:200]}")


def send(settings, mails: list[tuple[str, str, str]]) -> list[str]:
    """Send each email on its own (one recipient, no copy, no attachment)."""
    allowed = {C.EMAIL_STELLA, C.EMAIL_URIEL}
    problems = []
    if not mails:
        return problems
    brevo = bool(getattr(settings, "brevo_api_key", "") and getattr(settings, "email_from", ""))
    if brevo:
        for to, subj, body in mails:
            if to not in allowed:
                problems.append(f"recipient refused: {to}")
                continue
            try:
                _deliver_brevo(settings, to, subj, body)
                log.info("email sent to %s (Brevo)", to)
            except Exception as e:
                problems.append(f"Courriel à {to} non envoyé : {str(e).replace(settings.brevo_api_key, '***')}")
        return problems
    if not settings.smtp_user or not settings.smtp_password:
        return ["emails not sent: SMTP_USER / SMTP_PASSWORD missing"]
    for to, subj, body in mails:
        if to not in allowed:
            problems.append(f"recipient refused: {to}")
            continue
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.smtp_user, to, subj
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=settings.smtp_user.split("@")[-1])
        msg.set_content(body)
        try:
            _deliver(settings, msg)
            log.info("email sent to %s", to)
        except RuntimeError as e:
            problems.append(f"Courriel à {to} non envoyé : {e}")
    return problems


def final_alert(deals, f_ids, hotels, h_ids, now, to_check, expired, routes, hotels_scanned,
                problems: list[str], mail_problems: list[str], publish_problem: str = "", mode: str = "shadow") -> str:
    active_f = sum(1 for d in deals.values() if d.get("status") == "active")
    active_h = sum(1 for h in hotels.values() if h.get("status") == "active")
    lines = []
    if f_ids or h_ids:
        n = len(f_ids) + len(h_ids)
        lines.append(f"{n} nouvelle{'s' if n > 1 else ''} aubaine{'s' if n > 1 else ''} : {len(f_ids)} vol(s) au départ "
                     f"de Montréal, {len(h_ids)} hôtel(s) au Canada, en ligne : {active_f} vols et {active_h} hôtels")
        lines += _sections(deals, f_ids, hotels, h_ids, with_source=True)
        if to_check:
            lines.append("À VÉRIFIER\n" + to_check_lines(to_check))
        if any(expired):
            lines.append(f"Expirées : {expired[0]} vols, {expired[1]} hôtels")
        if mode == "live":
            lines.append("; ".join(mail_problems) if mail_problems else
                         f"Courriels envoyés à {C.EMAIL_STELLA} et {C.EMAIL_URIEL}")
        else:
            lines.append("Mode ombre : aucun courriel envoyé (brouillons dans le dossier de l'exécution).")
        lines.append(f"{C.SITE_URL}\n{_time(now)}")
    elif to_check:
        lines.append("À VÉRIFIER\n" + to_check_lines(to_check))
    else:
        lines.append(f"Aucune nouvelle aubaine ce balayage ({routes} routes et {hotels_scanned} hôtels comparés, "
                     f"{active_f} vols et {active_h} hôtels toujours actifs).")
    if problems:
        lines.append("Problèmes partiels : " + " ; ".join(problems))
    if publish_problem:
        lines.append(f"Page publique non mise à jour : {publish_problem}")
    return "\n\n".join(lines)
