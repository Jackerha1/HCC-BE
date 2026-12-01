"""Answering a chat question from an annotation (annotation reply).

When the reply switch of an app is on, the query is embedded with the setting's embedding model and
searched in the app's annotation collection; the best annotation at or above the score threshold
answers instead of the model, and the hit is kept as a hit history row [Hợp đồng: message_end
metadata.annotation_reply {"id", "account": {"id", "name"}}].
"""

from dataclasses import dataclass

from core.timefmt import utcnow

from .models import MessageAnnotation


@dataclass
class Hit:
    annotation: MessageAnnotation
    score: float


def match(app, query: str, message, caller) -> Hit | None:
    from . import index
    from .models import AppAnnotationHitHistory, AppAnnotationSetting, MessageAnnotation

    setting = AppAnnotationSetting.objects.filter(app_id=app.id).first()
    if setting is None or not query:
        return None
    found = index.search(app, setting, query)
    if found is None:
        return None
    annotation_id, score = found
    if score < (setting.score_threshold or 0):
        return None
    annotation = MessageAnnotation.objects.filter(id=annotation_id, app_id=app.id).first()
    if annotation is None:
        return None
    source = {"debugger": "console", "service-api": "api", "web-app": "web_app"}.get(caller.invoke_from, caller.invoke_from)
    AppAnnotationHitHistory.objects.create(
        app_id=app.id, annotation_id=annotation.id, source=source, question=query, account_id=caller.account_id or annotation.account_id,
        created_at=utcnow().replace(microsecond=0), score=score, message_id=message.id, annotation_question=annotation.question,
        annotation_content=annotation.content)
    MessageAnnotation.objects.filter(id=annotation.id).update(hit_count=annotation.hit_count + 1)
    return Hit(annotation, score)
