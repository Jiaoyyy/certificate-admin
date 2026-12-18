## ADDED Requirements

### Requirement: A2 批量签发与安全重试
系统 SHALL 将同一管理员使用同一键和相同内容的请求视为一次操作，实际发证和签发审计一一对应。

#### Scenario: 顺序重放与并发首发
- **WHEN** Alice 在独立初始数据上分别执行同键顺序重试和多个同键并发首发
- **THEN** 每组所有响应均为 200，操作 ID 和完整逐人结果一致，每名合格者仅新增一张证书和一条 issued 审计，各组仅一条操作

#### Scenario: 前端防重
- **WHEN** 管理员选择课程并提交，连续点击或丢失响应后重试
- **THEN** 进行中显示状态并禁止重复提交，不确定结果的重试复用原键和正文，完成后显示逐人结果

### Requirement: A3 拒绝键误用
系统 SHALL 拒绝已使用的键绑定其他合法课程或不同的合法正文，保留首次结果。

#### Scenario: 两种冲突
- **WHEN** Alice 成功后沿用原键，分别改为 East 第二门课程或仅改变 note
- **THEN** 两次均返回 409，不新增或覆盖操作、证书及审计，原请求仍可回放首次结果

### Requirement: A4 逐人资格及失败
系统 SHALL 为每位报名者给出明确结果，只有已完成且未获该课程证书者可以获证。

#### Scenario: 混合报名
- **WHEN** Alice 对包含已完成未发、未完成、已发证学员的课程批量签发
- **THEN** 分别返回 issued、skipped 和原因 incomplete、skipped 和原因 already_certified，仅 issued 有新序列号和签发审计

#### Scenario: 单人可恢复错误
- **WHEN** 验证环境模拟一位合格者写入发生可隔离错误
- **THEN** 此人返回 failed 和 issue_failed，无残留证书或审计，其他合格者正常签发，重放结果不变

### Requirement: A7 确认撤销及审计
系统 SHALL 在用户确认后撤销有效证书，重复撤销不重复记账。审计可追溯管理员、租户、证书、动作和时间。

#### Scenario: 取消撤销
- **WHEN** Alice 取消确认
- **THEN** 不发送撤销请求，状态和审计不变

#### Scenario: 首次与重复撤销
- **WHEN** Alice 确认撤销有效证书，随后再次请求撤销
- **THEN** 两次均返回 revoked，列表和详情刷新为已撤销，只新增一条 revoked 审计，原 issued 审计保留
