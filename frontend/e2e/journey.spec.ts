/**
 * 端到端验收：注册/自由学习、错题即时解析、资格与申请、管理员发卷、
 * 客观自动分/主观人工分/最终裁决、24h 补考提示、私有多轮 RAG 问答与联网缺项提示。
 *
 * 运行前提：
 * - Docker 栈已启动（web: 18086）且已执行 scripts/seed_demo.py（训练样例资料+24题题库+9天演示学员）。
 * - AI 任务由 scripts/e2e_worker.py（离线确定性替身 Provider）驱动；产品代码路径真实，
 *   仅模型 HTTP 层离线。真实云小样由 scripts/smoke_cloud.py 单独显式执行。
 * - 环境变量：E2E_ADMIN_USER/E2E_ADMIN_PASSWORD/E2E_LEARNER_USER/E2E_LEARNER_PASSWORD
 */
import { execFileSync } from 'node:child_process'
import * as path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const BACKEND_DIR = path.resolve(HERE, '../../backend')
const SHOT_DIR = path.resolve(HERE, '../../docs/screenshots')

const ADMIN_USER = process.env.E2E_ADMIN_USER || 'admin'
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD || ''
const LEARNER_USER = process.env.E2E_LEARNER_USER || 'demo-learner'
const LEARNER_PASSWORD = process.env.E2E_LEARNER_PASSWORD || ''

function runWorker() {
  const args = ['run', 'python', '-m', 'scripts.e2e_worker']
  if (process.env.E2E_DATABASE_URL) args.push('--database-url', process.env.E2E_DATABASE_URL)
  execFileSync('C:/Users/123/.local/bin/uv.exe', args,
    { cwd: BACKEND_DIR, stdio: 'inherit', timeout: 180_000 })
}

async function login(page: Page, username: string, password: string) {
  await page.goto('/login')
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码').fill(password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForURL(url => !url.pathname.startsWith('/login'), { timeout: 15_000 })
}

async function logout(page: Page) {
  await page.getByRole('button', { name: '退出登录' }).click()
  await page.waitForURL(/\/login/, { timeout: 15_000 })
}

test.describe.serial('导购培训平台端到端验收', () => {
  test.beforeAll(() => {
    expect(ADMIN_PASSWORD, '缺少 E2E_ADMIN_PASSWORD').toBeTruthy()
    expect(LEARNER_PASSWORD, '缺少 E2E_LEARNER_PASSWORD').toBeTruthy()
  })

  test('管理员：资料导入可追溯 + 题库发布', async ({ page }) => {
    await login(page, ADMIN_USER, ADMIN_PASSWORD)
    await page.goto('/admin/knowledge')
    await expect(page.getByText('服饰导购培训样例.csv')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('已入库').first()).toBeVisible()
    // 来源可追溯（file_hash#row）
    await expect(page.getByText(/来源: [0-9a-f]{12,}#r\d+/).first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/01-admin-knowledge.png` })

    await page.getByRole('button', { name: '题库' }).click()
    await expect(page.getByText('服饰导购原始题库（训练样例）')).toBeVisible()
    await expect(page.getByText('已发布').first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/02-admin-banks.png` })
    await logout(page)
  })

  test('学员：逐题反馈/错题本/刷完资格', async ({ page }) => {
    await login(page, LEARNER_USER, LEARNER_PASSWORD)
    await page.goto('/learning')
    await expect(page.getByText('学习进度（绑定题库）')).toBeVisible({ timeout: 15_000 })

    // 第一题故意答错（正确答案是 A）：立即显示错误 + 正确答案 + 解析
    const wrongOption = page.locator('button.btn', { hasText: /^B/ }).first()
    await wrongOption.click()
    await expect(page.getByRole('status')).toContainText('回答错误')
    await expect(page.getByRole('status')).toContainText('正确答案 A')
    await expect(page.getByRole('status')).toContainText('解析')
    await page.screenshot({ path: `${SHOT_DIR}/03-learning-feedback.png` })
    await page.getByRole('button', { name: /下一题/ }).click()

    // 错题本展示刚才的错题
    await page.getByRole('button', { name: '错题本' }).click()
    await expect(page.getByText(/上次选 B/).first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/04-wrong-questions.png` })

    // 回到逐题练习，把剩余题目全部答对（正确答案均为 A）
    await page.getByRole('button', { name: '逐题练习' }).click()
    for (let i = 0; i < 30; i++) {
      if (await page.getByText(/绑定题库已全部刷完/).isVisible().catch(() => false)) break
      const optionA = page.locator('main button.btn', { hasText: /^[A]/ }).first()
      if (!(await optionA.isVisible().catch(() => false))) break
      await optionA.click()
      const next = page.getByRole('button', { name: /下一题/ })
      await next.waitFor({ state: 'visible', timeout: 10_000 })
      await next.click()
    }
    await expect(page.getByText('绑定题库已全部刷完').first()).toBeVisible({ timeout: 20_000 })

    // 资格页：注册满168h + 刷完 → 可申请
    await page.goto('/exams')
    await expect(page.getByText('可申请', { exact: true })).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(/216\.0 \/ 168 小时|\/ 168 小时/)).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/05-exam-eligibility.png` })

    // 提交申请
    await page.getByRole('button', { name: /申请最终考核/ }).click()
    await expect(page.getByText('待管理员审批', { exact: true })).toBeVisible({ timeout: 15_000 })
    await logout(page)
  })

  test('管理员：批准、离线 worker 组卷、核对 AI 题并发卷', async ({ page }) => {
    await login(page, ADMIN_USER, ADMIN_PASSWORD)
    await page.goto('/admin/exams')
    await expect(page.getByText(LEARNER_USER)).toBeVisible({ timeout: 15_000 })
    await page.getByRole('button', { name: '批准并组卷' }).click()
    await expect(page.getByText(/已批准并创建试卷/)).toBeVisible({ timeout: 15_000 })

    // 真实任务管线 + 离线确定性 Provider：生成 4 道 AI 变式主观题
    runWorker()
    await page.reload()
    await page.getByRole('button', { name: '查看试卷' }).first().click()
    await expect(page.getByText('草稿（待核对发卷）')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('AI 变式').first()).toBeVisible()
    await expect(page.getByText(/生成任务: succeeded/)).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/06-admin-paper-draft.png` })

    await page.getByRole('button', { name: '核对无误并发卷' }).click()
    await expect(page.getByText('已发卷').first()).toBeVisible({ timeout: 15_000 })
    await logout(page)
  })

  test('学员：正式作答（无答案泄漏）并交卷', async ({ page }) => {
    await login(page, LEARNER_USER, LEARNER_PASSWORD)
    await page.goto('/exams')
    await page.getByRole('link', { name: '进入试卷' }).click()
    await page.waitForURL(/\/exams\/[0-9a-f-]{36}/, { timeout: 15_000 })

    // 作答前页面不出现答案/解析/评分要点
    const bodyBefore = await page.locator('body').innerText()
    expect(bodyBefore).not.toContain('正确答案')
    expect(bodyBefore).not.toContain('评分说明')

    // 16 道客观题全选 A（种子题库正确答案为 A）
    for (let i = 0; i < 16; i++) {
      const card = page.locator('.card.card-pad').filter({ hasText: '客观 · 单选' }).nth(i)
      await card.locator('button.btn', { hasText: /^A/ }).first().click()
      await page.waitForTimeout(250)
    }
    // 4 道主观题填写场景作答（失焦自动保存）
    const subjective = page.locator('.card.card-pad').filter({ hasText: '主观 · 场景题' })
    const count = await subjective.count()
    expect(count).toBe(4)
    for (let i = 0; i < count; i++) {
      const box = subjective.nth(i).locator('textarea')
      await box.fill('先核实订单时间与商品状态，引用公司案例区分质量问题与非质量问题的运费责任；无法确定的口径列出待主管确认事项，不私自承诺折扣或退换。')
      await box.blur()
      await page.waitForTimeout(250)
    }
    await page.screenshot({ path: `${SHOT_DIR}/07-exam-taking.png` })

    await page.getByRole('button', { name: /交卷/ }).click()
    await expect(page.getByText(/待人工评分/)).toBeVisible({ timeout: 20_000 })
    await expect(page.getByText('60.00 / 60.00')).toBeVisible()
    await logout(page)
  })

  test('管理员：人工评分 4 题并显式裁决 failed', async ({ page }) => {
    await login(page, ADMIN_USER, ADMIN_PASSWORD)
    await page.goto('/admin/exams')
    await page.getByRole('button', { name: '查看试卷' }).first().click()
    await expect(page.getByText('待人工评分')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(/客观题系统判分：60.00/)).toBeVisible()

    // 逐题人工评分（0-10 + 评语）
    const scoreInputs = page.locator('input[type="number"]')
    expect(await scoreInputs.count()).toBe(4)
    for (let i = 0; i < 4; i++) {
      await scoreInputs.nth(i).fill('8')
      const feedback = page.locator('textarea[placeholder="评语（必填）"]').nth(i)
      await feedback.fill('引用内部案例准确，条件差异分析到位，待确认事项清晰。')
      await page.getByRole('button', { name: /(提交评分|更新评分)/ }).nth(i).click()
      await page.waitForTimeout(500)
    }
    await expect(page.getByText(/主观评分进度 4\/4/)).toBeVisible({ timeout: 15_000 })
    await page.screenshot({ path: `${SHOT_DIR}/08-admin-grading.png` })

    // 最终裁决：总分 92 也不自动通过，管理员显式 failed（演示补考等待）
    await page.getByRole('button', { name: '最终裁决' }).click()
    await page.getByRole('button', { name: '未通过 failed' }).click()
    await page.getByLabel('裁决原因（学员可见）').fill('客观与主观整体达标，但主观作答未逐条注明案例来源版本；按训练要求本轮判未通过，24小时后可申请补考。')
    await page.getByRole('button', { name: '确认裁决' }).click()
    await expect(page.getByText(/裁决：未通过/)).toBeVisible({ timeout: 15_000 })
    await logout(page)
  })

  test('学员：结果反馈与 24h 补考等待提示', async ({ page }) => {
    await login(page, LEARNER_USER, LEARNER_PASSWORD)
    await page.goto('/exams')
    await expect(page.getByText('上次考核未通过，补考等待中（24小时后可再申请）')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(/最早申请时间/)).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/09-exam-result-retake.png` })

    await page.getByRole('link', { name: '查看结果' }).click()
    await expect(page.getByText(/未通过/).first()).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(/裁决原因/)).toBeVisible()
    // 裁决后公开正确答案与解析
    await expect(page.getByText(/解析：/).first()).toBeVisible()
    await logout(page)
  })

  test('学员：RAG 问答（内部引用 / 无案例固定话术 / 联网缺项）', async ({ page }) => {
    await login(page, LEARNER_USER, LEARNER_PASSWORD)
    await page.goto('/assistant')
    // 第一问：有内部案例
    await page.getByRole('textbox').fill('顾客说收到的衣服有破损，想退货，运费谁出？')
    await page.getByRole('button', { name: /发送/ }).click()
    runWorker()
    await expect(page.getByText('内部案例').first()).toBeVisible({ timeout: 30_000 })
    await page.getByRole('button', { name: /查看内部依据/ }).click()
    await expect(page.getByText(/来源: chat-demo|来源: [0-9a-f]{8,}#r\d+/).first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/10-assistant-internal-case.png` })

    // 第二问：多轮指代（用同一会话历史）
    await page.getByRole('textbox').fill('你刚才说的第一种情况，需要顾客提供什么凭证？')
    await page.getByRole('button', { name: /发送/ }).click()
    runWorker()
    await page.waitForTimeout(1000)

    // 第三问：知识库没有的场景 → 固定话术 + 联网未配置提示
    await page.getByRole('textbox').fill('顾客要求用积分兑换航天旅行套餐，公司政策是什么？')
    await page.getByRole('button', { name: /发送/ }).click()
    runWorker()
    await expect(page.getByText(/当前知识库中未检索到可直接适用的案例/).first()).toBeVisible({ timeout: 30_000 })
    await expect(page.getByText('联网搜索未配置').first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/11-assistant-no-case.png` })

    // 标记待补案例
    await page.getByRole('button', { name: '标记待补案例' }).last().click()
    await expect(page.getByText('已标记待补充').last()).toBeVisible({ timeout: 15_000 })
    await logout(page)
  })

  test('管理员：待补案例列表', async ({ page }) => {
    await login(page, ADMIN_USER, ADMIN_PASSWORD)
    await page.goto('/admin/knowledge')
    await page.getByRole('button', { name: '待补案例' }).click()
    await expect(page.getByText(/学员标记的待补充案例/)).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText(LEARNER_USER).first()).toBeVisible()
    await page.screenshot({ path: `${SHOT_DIR}/12-admin-gaps.png` })
    await logout(page)
  })

  test('响应式：1280 与 375 宽度基本可用', async ({ page }) => {
    await login(page, LEARNER_USER, LEARNER_PASSWORD)
    await page.setViewportSize({ width: 1280, height: 800 })
    await page.goto('/learning')
    await expect(page.getByText('学习进度（绑定题库）')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('24/24', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
    await page.screenshot({ path: `${SHOT_DIR}/13-responsive-1280.png` })
    await page.setViewportSize({ width: 375, height: 812 })
    await page.reload()
    await expect(page.getByText('学习进度（绑定题库）')).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('24/24', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
    await page.screenshot({ path: `${SHOT_DIR}/14-responsive-375.png` })
  })
})
