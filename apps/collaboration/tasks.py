"""Mail of the collaboration layer: a member mentioned in a workflow comment or a reply.

Registered under the Dify 1.20.0 task name ([Hợp đồng]: the harness runs jobs by name); the wording is this backend's
own (templates/mail/comment-mention*.txt).
"""

from celery import shared_task

from core import mail


@shared_task(name="tasks.mail_workflow_comment_task.send_workflow_comment_mention_email_task")
def send_workflow_comment_mention_email_task(language: str, to: str, mentioned_name: str, commenter_name: str, app_name: str,
                                             content: str, url: str):
    subject, text = mail.render("comment-mention", language, {"mentioned": mentioned_name, "commenter": commenter_name,
                                                               "app": app_name, "content": content, "url": url})
    mail.send(to, subject, text)
