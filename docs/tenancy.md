# 鉴权与多租户设计

## 1. 为什么用 database-per-tenant

当前存储是 SQLite，单文件、零运维。要做真正的租户隔离，有两个选择：

1. 给每张业务表加 `tenant_id`，所有查询强制过滤；
2. 每个租户一个独立数据库文件。

项目里表多、SQL 有 100+ 处，逐条加 `tenant_id` 容易漏掉一条就造成越权读取。  
所以这里选 **database-per-tenant**：

```text
data/orchard.db                 # default 租户（演示数据）
data/tenants/farm-a.db          # 租户 farm-a
data/tenants/farm-b.db          # 租户 farm-b
```

`backend/db.py` 根据 `backend/tenancy.py` 的上下文选择数据库文件；新租户第一次访问时自动建表。  
数据在物理上分开，不存在“某条 SQL 忘了过滤”的越权问题。

## 2. 请求链路

```text
Authorization: Bearer <JWT>
        │
        ▼
auth.resolve_identity()
  ├─ tenant_id / role / sub
  ▼
tenancy.use_tenant(tenant_id)
        │
        ▼
db.get_conn() → data/tenants/<tenant>.db
        │
        ▼
路由 / service / repository 无需感知租户
```

JWT 示例：

```json
{
  "tenant_id": "farm-a",
  "sub": "user-001",
  "role": "farmer",
  "iss": "lychee-orchard",
  "exp": 1760000000
}
```

## 3. 公开访问

消费者扫码溯源不应该要求登录：

- `/api/trace/{code}?tenant=farm-a`：公开；
- `/api/trace-verify?tenant=farm-a`：公开；
- `/api/pests`、`/api/pesticides`：知识库只读，公开；
- `/healthz`、`/readyz`、`/docs`、静态资源：公开。

批次二维码在非默认租户下会带 `&tenant=`，扫码后溯源页把 tenant 传给 API。

## 4. 本地试用

```bash
# .env
AUTH_ENABLED=1
JWT_SECRET=至少32字节的随机字符串
JWT_ISSUER=lychee-orchard

# 创建用户（密码交互输入）
E:/python.exe tools/create_user.py --tenant default --username farmer --role farmer

# 登录拿 access + refresh
curl -X POST http://127.0.0.1:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"tenant_id":"default","username":"farmer","password":"..."}'
```

`/api/auth/refresh` 轮换刷新令牌，`/api/auth/logout` 吊销；刷新令牌只存 SHA-256 哈希。

```bash
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8000/api/plots
```

不带 token 访问业务接口会返回 401；`/healthz`、`/api/pests` 等公开路径不受影响。

管理员接口：

```text
GET  /api/admin/tenants
POST /api/admin/tenants   {"tenant_id":"farm-a","seed_demo":false}
```

`seed_demo=true` 会给新租户写入一份完整演示数据，适合本地验收；生产应传 `false`。

## 5. 限制与生产化路径

当前限制：

- 有登录/刷新/登出接口，但没有开放注册；用户由管理员用 `tools/create_user.py` 创建；
- H5 / 小程序已接入登录与自动刷新；
- 管理员没有租户列表/开通接口，新租户第一次请求时自动建库；
- 跨租户统计（平台级看板）需要单独扫描各租户库；
- 多 worker 共享同一文件系统时，SQLite 文件锁仍是瓶颈；
- 备份要按租户文件分别做。

生产建议：

1. 换 Postgres（`DATABASE_URL`，已提供 `backend/pg.py` 适配层）；
2. 用 schema-per-tenant（已实现 default→public、其它→tenant_*）或 `tenant_id` 行级隔离 + RLS；
3. 已有刷新 token 与角色；补租户停用、配额和账号生命周期；
4. 管理端单独鉴权，平台级统计走汇总库；
5. 每个租户的连接池、备份、配额独立。

## 6. 用户级数据归属

租户隔离之外，同一租户内还有用户级权限：

```text
admin / local  → 整个租户
farmer         → plots.owner_id = 当前 user_id，或被 plot_assignments 授权的地块
technician     → 被 plot_assignments 授权的地块，以及自己拥有的地块
```

- 新建地块时，`farmer` 自动写入 `owner_id`；`admin` 创建的地块 `owner_id` 为空，全租户可见；
- 管理员可通过 `GET /api/admin/plots`、`POST /api/admin/plots/{id}/assign`、`DELETE /api/admin/plots/{id}/assign/{user_id}`、`POST /api/admin/plots/{id}/transfer` 分配/转移地块；
- 识别、农事、用药、批次、待办、看板、合规明细都通过 `plot_id` 继承地块归属；
- Agent 工具读取识别/地块/安全间隔期时复用同一套过滤；Agent run / proposal 也按 recognition 所属地块过滤；
- 公开溯源按溯源码访问，不做用户级过滤（溯源码本身是凭证）；
- 登录、提案确认/拒绝、租户开通、地块分配/转移会写 `audit_log`，管理员可通过 `GET /api/admin/audit` 查看。

这意味着：同一个 `tenant_id` 下，张三和李四只看到各自的地块；管理员能看到全部。
