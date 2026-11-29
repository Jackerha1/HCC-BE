"""POST /invoke/<kind> with a JSON body of arguments: run one backwards invocation, answer JSON.

Every kind maps to one inner API route the plugin daemon calls on the backend:
  llm, llm-blocking      /inner/api/invoke/llm
  llm-structured         /inner/api/invoke/llm/structured-output
  embed                  /inner/api/invoke/text-embedding
  embed-multimodal       /inner/api/invoke/multimodal-embedding
  rerank                 /inner/api/invoke/rerank
  rerank-multimodal      /inner/api/invoke/multimodal-rerank
  tts, stt, moderation   /inner/api/invoke/tts, /speech2text, /moderation
  summary                /inner/api/invoke/summary
  tool                   /inner/api/invoke/tool
  app-chat               /inner/api/invoke/app
  app-info               /inner/api/fetch/app/info
  parameter-extractor    /inner/api/invoke/parameter-extractor
  question-classifier    /inner/api/invoke/question-classifier
  upload                 /inner/api/upload/file/request (then the file itself to the URL it returns)
  settings               endpoint settings as the daemon hands them over (secret ones decrypted
                         through /inner/api/invoke/encrypt)
Errors raised by an invocation are answered as {"ok": false, "error", "message"} with status 200,
so the backend's error text is part of what the parity replay compares.
"""

import base64
import io
import json
from collections.abc import Mapping

from dify_plugin import Endpoint
from dify_plugin.core.entities.invocation import InvokeType
from dify_plugin.entities.model import ModelType
from dify_plugin.entities.model.llm import LLMModelConfig
from dify_plugin.entities.model.message import SystemPromptMessage, UserPromptMessage
from dify_plugin.entities.model.moderation import ModerationModelConfig
from dify_plugin.entities.model.rerank import MultiModalRerankModelConfig, RerankModelConfig
from dify_plugin.entities.model.speech2text import Speech2TextModelConfig
from dify_plugin.entities.model.text_embedding import MultiModalEmbeddingModelConfig, TextEmbeddingModelConfig
from dify_plugin.entities.model.tts import TTSModelConfig
from dify_plugin.entities.tool import ToolProviderType
from dify_plugin.entities.workflow_node import ClassConfig, ModelConfig, ParameterConfig
from werkzeug import Request, Response


def _plain(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, bytes):
        return {"bytes": len(value)}
    return value


def _messages(args):
    messages = []
    if args.get("system"):
        messages.append(SystemPromptMessage(content=args["system"]))
    messages.append(UserPromptMessage(content=args["prompt"]))
    return messages


class InvokeEndpoint(Endpoint):
    def _invoke(self, r: Request, values: Mapping, settings: Mapping) -> Response:
        kind = values["kind"]
        args = r.get_json(silent=True) or {}
        handler = getattr(self, "_" + kind.replace("-", "_"), None)
        if handler is None:
            body = {"ok": False, "error": "UnknownKind", "message": kind}
        else:
            try:
                body = {"ok": True, "result": _plain(handler(args, settings))}
            except Exception as exc:  # noqa: BLE001 - the error text is what gets compared
                body = {"ok": False, "error": type(exc).__name__, "message": str(exc)}
        return Response(json.dumps(body, ensure_ascii=False, sort_keys=True), status=200, content_type="application/json")

    # ------------------------------------------------------------------ models
    def _llm_config(self, args):
        return LLMModelConfig(
            provider=args["provider"], model=args["model"], mode=args.get("mode", "chat"), completion_params=args.get("params", {})
        )

    def _llm(self, args, settings):
        chunks = list(
            self.session.model.llm.invoke(
                model_config=self._llm_config(args), prompt_messages=_messages(args), stop=args.get("stop"), stream=True
            )
        )
        text = "".join(c.delta.message.content for c in chunks if isinstance(c.delta.message.content, str))
        last = chunks[-1] if chunks else None
        usage = last.delta.usage if last and last.delta.usage else None
        return {
            "chunks": len(chunks),
            "text": text,
            "model": last.model if last else None,
            "finish_reason": last.delta.finish_reason if last else None,
            "usage": {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens} if usage else None,
        }

    def _llm_blocking(self, args, settings):
        result = self.session.model.llm.invoke(model_config=self._llm_config(args), prompt_messages=_messages(args), stream=False)
        return {
            "text": result.message.content,
            "model": result.model,
            "usage": {"prompt_tokens": result.usage.prompt_tokens, "completion_tokens": result.usage.completion_tokens},
        }

    def _llm_structured(self, args, settings):
        result = self.session.model.llm_structured_output.invoke(
            model_config=self._llm_config(args), prompt_messages=_messages(args), structured_output_schema=args["schema"], stream=False
        )
        return {"text": result.message.content, "structured_output": result.structured_output}

    def _embed(self, args, settings):
        config = TextEmbeddingModelConfig(provider=args["provider"], model=args["model"], model_type=ModelType.TEXT_EMBEDDING)
        result = self.session.model.text_embedding.invoke(model_config=config, texts=args["texts"])
        return {
            "count": len(result.embeddings),
            "dims": len(result.embeddings[0]) if result.embeddings else 0,
            "head": [round(x, 6) for x in result.embeddings[0][:4]] if result.embeddings else [],
            "model": result.model,
            "tokens": result.usage.tokens if result.usage else None,
        }

    def _embed_multimodal(self, args, settings):
        config = MultiModalEmbeddingModelConfig(
            provider=args["provider"], model=args["model"], model_type=ModelType.TEXT_EMBEDDING, **args.get("config", {})
        )
        result = self.session.model.text_embedding.invoke_multimodal(model_config=config, documents=args["documents"])
        return {"count": len(result.embeddings)}

    def _rerank(self, args, settings):
        config = RerankModelConfig(
            provider=args["provider"],
            model=args["model"],
            model_type=ModelType.RERANK,
            score_threshold=args.get("score_threshold", 0.0),
            top_n=args.get("top_n", 10),
        )
        result = self.session.model.rerank.invoke(model_config=config, docs=args["docs"], query=args["query"])
        return {"model": result.model, "docs": [{"index": d.index, "text": d.text, "score": round(d.score, 6)} for d in result.docs]}

    def _rerank_multimodal(self, args, settings):
        config = MultiModalRerankModelConfig(provider=args["provider"], model=args["model"], model_type=ModelType.RERANK)
        result = self.session.model.rerank.invoke_multimodal(model_config=config, query=args["query"], docs=args["docs"])
        return {"docs": len(result.docs)}

    def _tts(self, args, settings):
        config = TTSModelConfig(provider=args["provider"], model=args["model"], model_type=ModelType.TTS, voice=args.get("voice", "alloy"))
        audio = b"".join(self.session.model.tts.invoke(model_config=config, content_text=args["text"]))
        return {"bytes": len(audio)}

    def _stt(self, args, settings):
        config = Speech2TextModelConfig(provider=args["provider"], model=args["model"], model_type=ModelType.SPEECH2TEXT)
        return {"text": self.session.model.speech2text.invoke(model_config=config, file=io.BytesIO(base64.b64decode(args["audio"])))}

    def _moderation(self, args, settings):
        config = ModerationModelConfig(provider=args["provider"], model=args["model"], model_type=ModelType.MODERATION)
        return {"flagged": self.session.model.moderation.invoke(model_config=config, text=args["text"])}

    def _summary(self, args, settings):
        return {
            "summary": self.session.model.summary.invoke(
                text=args["text"], instruction=args.get("instruction", ""), min_summarize_length=args.get("min_length", 0)
            )
        }

    # ------------------------------------------------------------------ tools, apps, nodes, files
    def _tool(self, args, settings):
        messages = self.session.tool.invoke(
            ToolProviderType(args.get("provider_type", "builtin")), args["provider"], args["tool"], args.get("parameters", {})
        )
        return [{"type": m.type.value if hasattr(m.type, "value") else m.type, "message": _plain(m.message)} for m in messages]

    def _app_chat(self, args, settings):
        return self.session.app.chat.invoke(
            app_id=args["app_id"],
            query=args.get("query", ""),
            inputs=args.get("inputs", {}),
            response_mode="blocking",
            conversation_id=args.get("conversation_id"),
        )

    def _app_info(self, args, settings):
        return self.session.app.fetch_app_invocation.get(app_id=args["app_id"])

    def _node_model(self, args):
        return ModelConfig(
            provider=args["provider"], name=args["model"], mode=args.get("mode", "chat"), completion_params=args.get("params", {})
        )

    def _parameter_extractor(self, args, settings):
        parameters = [ParameterConfig(**p) for p in args["parameters"]]
        return self.session.workflow_node.parameter_extractor.invoke(
            parameters=parameters, model=self._node_model(args), query=args["query"], instruction=args.get("instruction", "")
        )

    def _question_classifier(self, args, settings):
        classes = [ClassConfig(**c) for c in args["classes"]]
        return self.session.workflow_node.question_classifier.invoke(
            classes=classes, model=self._node_model(args), query=args["query"], instruction=args.get("instruction", "")
        )

    def _upload(self, args, settings):
        """The backend answers with the URL the file goes to. A deployment without FILES_URL answers a
        relative URL, which the SDK cannot use, so the probe completes it with args["files_base"]
        (a recorder port in front of the backend) and uploads the file itself."""
        import requests

        content = args.get("text", "parity probe file").encode()
        filename, mimetype = args.get("filename", "probe.txt"), args.get("mimetype", "text/plain")
        answer = None
        for data in self.session.file._backwards_invoke(InvokeType.UploadFile, dict, {"filename": filename, "mimetype": mimetype}):
            answer = data
        url = answer["url"]
        if url.startswith("/"):
            url = args["files_base"].rstrip("/") + url
        response = requests.post(url, files={"file": (filename, content, mimetype)}, timeout=60)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        return {
            "request": {k: v for k, v in answer.items() if k != "url"},
            "relative": answer["url"].startswith("/"),
            "status": response.status_code,
            "file": body,
        }

    def _settings(self, args, settings):
        return dict(settings)
