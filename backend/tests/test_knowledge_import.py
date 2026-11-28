"""T02：资料导入的真实行为测试。"""
import io


CSV_HEADER = "question,answer,category,intent,tags,source,confidence,content_type"


def csv_bytes(rows: list[str], header: str = CSV_HEADER, bom: bool = False) -> bytes:
    body = "\r\n".join([header, *rows]) + "\r\n"
    data = body.encode("utf-8")
    return (b"\xef\xbb\xbf" + data) if bom else data


def upload(client, data: bytes, filename="export.csv", content_type="text/csv"):
    return client.post(
        "/api/v1/admin/imports/preview",
        files={"file": (filename, io.BytesIO(data), content_type)},
    )


async def admin_preview_commit(client, admin_headers, data: bytes, filename="export.csv"):
    preview = await upload(client, data, filename)
    assert preview.status_code == 200, preview.text
    batch = preview.json()
    commit = await client.post(f"/api/v1/admin/imports/{batch['id']}/commit", headers=admin_headers)
    assert commit.status_code == 200, commit.text
    return batch, commit.json()


# --- 权限 -------------------------------------------------------------------

async def test_anonymous_import_401(client):
    response = await upload(client, csv_bytes([]))
    assert response.status_code == 401


async def test_learner_import_403(client, learner_headers):
    response = await upload(client, csv_bytes([]), )
    assert response.status_code in (401, 403)
    response = await client.post("/api/v1/admin/imports/preview", headers=learner_headers,
                                 files={"file": ("a.csv", io.BytesIO(b"question,answer\nq,a\n"), "text/csv")})
    assert response.status_code == 403


# --- CSV 解析 ---------------------------------------------------------------

async def test_preview_parses_real_eight_column_csv(client, admin_headers):
    rows = [
        # 引号内逗号
        '七天无理由退货怎么申请,"在订单页点击""申请售后""，选择退货退款",售后,退换货,"退货,售后",session-1001,0.92,qa',
        # 多行答案
        '运费谁承担,"非质量问题退货运费由买家承担；\n质量问题由商家承担",售后,运费,运费,session-1002,0.88,qa',
        '会员有什么折扣,会员日全场九折,会员,折扣,会员;折扣,,0.75,qa',
    ]
    response = await upload(client, csv_bytes(rows, bom=True))
    assert response.status_code == 200
    batch = response.json()
    assert batch["total_rows"] == 3
    assert batch["valid_rows"] == 3
    assert batch["invalid_rows"] == []
    sample = batch["sample"][0]
    assert sample["question"] == "七天无理由退货怎么申请"
    assert "申请售后" in sample["answer"]
    assert sample["tags"] == ["退货", "售后"]
    assert sample["source_ref"] == "session-1001"
    # 预览不调用模型
    assert batch["status"] == "preview"


async def test_preview_rejects_rows_missing_required_fields(client, admin_headers):
    rows = [
        ",只有答案没有问题",                       # 缺 question
        '正常问题,"正常答案",售后,x,,,0.5,qa',
        '缺答案的问题,,售后,x,,,0.5,qa',          # 空 answer
    ]
    response = await upload(client, csv_bytes(rows))
    assert response.status_code == 200
    batch = response.json()
    assert batch["valid_rows"] == 1
    assert len(batch["invalid_rows"]) == 2
    reasons = {item["row"]: item["reason"] for item in batch["invalid_rows"]}
    assert "question" in reasons[1]
    assert "answer" in reasons[3]


async def test_preview_rejects_missing_header(client, admin_headers):
    response = await upload(client, b"foo,bar\r\n1,2\r\n")
    assert response.status_code == 422
    assert response.json()["code"] == "bad_header"


async def test_preview_rejects_oversize_file(client, admin_headers, settings):
    big = b"question,answer\r\n" + b"q,a\n" * ((settings.import_max_bytes // 4) + 16)
    assert len(big) > settings.import_max_bytes
    response = await upload(client, big)
    assert response.status_code == 413


async def test_preview_accepts_json_items(client, admin_headers):
    payload = '{"items": [{"question": "如何换货", "answer": "联系售后换货", "category": "售后"}]}'
    response = await upload(client, payload.encode("utf-8"), filename="export.json",
                            content_type="application/json")
    assert response.status_code == 200
    assert response.json()["valid_rows"] == 1


async def test_preview_rejects_bad_json(client, admin_headers):
    response = await upload(client, b"{not json", filename="bad.json", content_type="application/json")
    assert response.status_code == 422


# --- 提交与幂等 -------------------------------------------------------------

async def test_commit_creates_traceable_items(client, admin_headers):
    rows = ['退货流程是什么,"订单页申请售后",售后,退换货,"退货",,0.9,qa']
    batch, result = await admin_preview_commit(client, admin_headers, csv_bytes(rows))
    assert result["item_count"] == 1
    listing = await client.get("/api/v1/admin/knowledge", headers=admin_headers)
    items = listing.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["question"] == "退货流程是什么"
    # 来源可追溯：file_hash + 行号；无会话 ID 时不捏造
    assert batch["file_hash"] in item["source_locator"]
    assert item["row_number"] == 1
    assert item["source_ref"] == ""
    assert item["status"] == "active"


async def test_commit_idempotent_by_file_hash(client, admin_headers):
    data = csv_bytes(['问题A,"答案A",售后,x,,,0.5,qa'])
    batch1, result1 = await admin_preview_commit(client, admin_headers, data)
    # 相同文件重新预览+提交：不重复建条目
    preview2 = await upload(client, data)
    assert preview2.json()["id"] == batch1["id"]
    commit2 = await client.post(f"/api/v1/admin/imports/{batch1['id']}/commit", headers=admin_headers)
    assert commit2.status_code == 200
    assert commit2.json()["item_count"] == result1["item_count"]
    listing = await client.get("/api/v1/admin/knowledge", headers=admin_headers)
    assert listing.json()["total"] == 1


async def test_commit_without_valid_rows_409(client, admin_headers):
    response = await upload(client, csv_bytes([",没有有效行"]))
    batch = response.json()
    commit = await client.post(f"/api/v1/admin/imports/{batch['id']}/commit", headers=admin_headers)
    assert commit.status_code == 409


# --- 管理维护 ---------------------------------------------------------------

async def test_admin_can_disable_and_edit_knowledge(client, admin_headers):
    data = csv_bytes(['旧规则,"旧答案",售后,x,,,0.5,qa'])
    _, result = await admin_preview_commit(client, admin_headers, data)
    item_id = result["items"][0]["id"]
    # 停用
    patch = await client.patch(f"/api/v1/admin/knowledge/{item_id}", headers=admin_headers,
                               json={"status": "disabled", "expected_version": 1})
    assert patch.status_code == 200
    assert patch.json()["status"] == "disabled"
    # 编辑成新版本，保留来源
    patch = await client.patch(f"/api/v1/admin/knowledge/{item_id}", headers=admin_headers,
                               json={"answer": "新答案", "expected_version": 2})
    assert patch.status_code == 200
    assert patch.json()["version"] == 3
    assert patch.json()["answer"] == "新答案"
    # 旧版本冲突
    conflict = await client.patch(f"/api/v1/admin/knowledge/{item_id}", headers=admin_headers,
                                  json={"answer": "再改", "expected_version": 2})
    assert conflict.status_code == 409


async def test_learner_cannot_read_admin_knowledge(client, learner_headers):
    response = await client.get("/api/v1/admin/knowledge", headers=learner_headers)
    assert response.status_code == 403
