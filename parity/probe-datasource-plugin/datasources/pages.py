from collections.abc import Generator
from typing import Any

from dify_plugin.entities.datasource import (
    DatasourceGetPagesResponse,
    DatasourceMessage,
    GetOnlineDocumentPageContentRequest,
    OnlineDocumentInfo,
    OnlineDocumentPage,
)
from dify_plugin.interfaces.datasource.online_document import OnlineDocumentDatasource

WORKSPACE = "parity-workspace"
PAGE = OnlineDocumentPage(page_id="trang-thu", page_name="Trang thử", type="page", last_edited_time="2026-12-04T00:00:00Z")
CONTENT = "Thủ tục cấp đổi giấy phép lái xe: nộp đơn, ảnh và bản sao giấy phép cũ."


class PagesDatasource(OnlineDocumentDatasource):
    def _get_pages(self, datasource_parameters: dict[str, Any]) -> DatasourceGetPagesResponse:
        info = OnlineDocumentInfo(workspace_id=WORKSPACE, workspace_name="Parity workspace", workspace_icon="", total=1, pages=[PAGE])
        return DatasourceGetPagesResponse(result=[info])

    def _get_content(self, page: GetOnlineDocumentPageContentRequest) -> Generator[DatasourceMessage]:
        yield self.create_variable_message("content", CONTENT)
        yield self.create_variable_message("page_id", page.page_id)
        yield self.create_variable_message("workspace_id", WORKSPACE)
