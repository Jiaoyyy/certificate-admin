import React from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import App from './App'

const alice = 'alice@east.test'
const bob = 'bob@west.test'
const course = { id: 3, title: 'Safety 101', completed_count: 2, total_count: 3 }
const cert = {
  id: 8, serial: 'EAST-8', learner_name: 'Alex Lee', course_title: 'Safety 101',
  status: 'valid', issue_local: '2026-01-11 00:30'
}
const json = data => Promise.resolve(Response.json(data))
const list = (row = cert) => json({ items: [row], total: 1 })

function mount(handler, courses = [course]) {
  const fetch = vi.fn((url, options) => {
    if (url === '/api/courses') return json(courses)
    return handler(url, options)
  })
  vi.stubGlobal('fetch', fetch)
  render(<App />)
  return fetch
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('切换身份时忽略迟到响应，只显示当前租户本地时间', async () => {
  const pending = Promise.withResolvers()
  mount((url, { headers }) => headers['X-Actor'] === alice ? pending.promise :
    list({ ...cert, serial: 'WEST-8', issue_local: '2026-01-10 21:30' }))
  await screen.findByText('正在加载证书…')
  fireEvent.change(screen.getByLabelText('管理员'), { target: { value: bob } })
  await screen.findByText('WEST-8')
  await act(async () => pending.resolve(await list()))
  screen.getByText('2026-01-10 21:30')
  expect(screen.queryByText('EAST-8')).toBeNull()
})

test('列表错误可重试，空结果不保留旧记录', async () => {
  const load = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: '暂不可用' }, { status: 503 }))
    .mockImplementationOnce(() => list())
    .mockImplementationOnce(() => json({ items: [], total: 0 }))
  mount(load)
  await screen.findByText('暂不可用')
  fireEvent.click(screen.getByText('重试'))
  await screen.findByText('EAST-8')
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '不存在' } })
  await screen.findByText('没有匹配的证书')
  expect(screen.queryByText('EAST-8')).toBeNull()
})

test('第二页导出保留查询、排序和身份，排除分页，排序后回到首页', async () => {
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  URL.createObjectURL = vi.fn(() => 'blob:test')
  URL.revokeObjectURL = vi.fn()
  const fetch = mount(url => url.startsWith('/api/certificates/export') ?
    Promise.resolve(new Response('learner_name')) : json({ items: [cert], total: 21 }))
  await screen.findByText('EAST-8')
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Alex Lee' } })
  await screen.findByText('EAST-8')
  fireEvent.click(screen.getByText('学员'))
  await screen.findByText('EAST-8')
  fireEvent.click(screen.getByLabelText('下一页'))
  await screen.findByText('EAST-8')
  expect(fetch.mock.lastCall[0]).toContain('page=2')
  fireEvent.click(screen.getByText('导出 CSV'))
  await waitFor(() => expect(click).toHaveBeenCalledOnce())
  expect(fetch.mock.lastCall[0]).toBe('/api/certificates/export?course_id=3&q=Alex+Lee&sort=learner_name&order=asc')
  expect(fetch.mock.lastCall[1].headers['X-Actor']).toBe(alice)
  fireEvent.click(screen.getByText('学员'))
  await screen.findByText('EAST-8')
  expect(fetch.mock.lastCall[0]).toContain('order=desc&page=1')
})

test('发证禁止连点，网络失败重用原键和正文，逐人失败以新键重试', async () => {
  const pending = Promise.withResolvers()
  const issue = vi.fn().mockImplementationOnce(() => pending.promise).mockImplementation(() => json({
    operation_id: 42, outcomes: [
      { learner_id: 1, learner_name: 'Pat', result: 'issued', serial: 'NEW-1' },
      { learner_id: 2, learner_name: 'Kim', result: 'skipped', reason: 'incomplete' },
      { learner_id: 3, learner_name: 'Alex', result: 'skipped', reason: 'already_certified' },
      { learner_id: 4, learner_name: 'Tess', result: 'failed', reason: 'issue_failed' },
    ]
  }))
  mount((url, options) => url === '/api/courses/3/issue' ? issue(options) : list())
  const submit = await screen.findByText('批量签发')
  fireEvent.click(submit)
  expect(submit.disabled).toBe(true)
  fireEvent.click(submit)
  expect(issue).toHaveBeenCalledOnce()
  pending.reject(new TypeError('offline'))
  fireEvent.click(await screen.findByText('重试本次签发'))
  await screen.findByText('NEW-1')
  screen.getByText('课程未完成')
  screen.getByText('已有有效证书')
  screen.getByText('签发失败')
  const first = issue.mock.calls[0][0]
  expect(first.headers['Idempotency-Key']).toBeTruthy()
  expect(issue.mock.calls[1][0]).toEqual(first)
  fireEvent.click(screen.getByText('批量签发'))
  await screen.findByText('NEW-1')
  expect(issue.mock.calls[2][0].headers['Idempotency-Key']).not.toBe(first.headers['Idempotency-Key'])
})

test('详情撤销必须确认，取消无请求，成功同步更新详情与列表', async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  const revoked = { ...cert, status: 'revoked' }
  const revoke = vi.fn(() => json(revoked))
  mount((url, options) => {
    if (url.endsWith('/8')) return json(cert)
    if (url.endsWith('/8/revoke')) return revoke(options)
    return list(revoke.mock.calls.length ? revoked : cert)
  })
  fireEvent.click(await screen.findByText('详情'))
  const detail = within(screen.getByRole('dialog'))
  fireEvent.click(await detail.findByText('撤销证书'))
  fireEvent.click(detail.getByText('取消'))
  expect(revoke).not.toHaveBeenCalled()
  fireEvent.click(detail.getByText('撤销证书'))
  fireEvent.click(detail.getByText('确认撤销'))
  await waitFor(() => expect(screen.getAllByText('已撤销')).toHaveLength(2))
  expect(revoke).toHaveBeenCalledOnce()
  expect(revoke.mock.calls[0][0].body).toBeUndefined()
})

const courses = [course, { ...course, id: 4, title: 'First Aid' }]

test('首屏等待课程，切课重置页码与批次，保留检索和排序并忽略迟到响应', async () => {
  const pending = Promise.withResolvers()
  const fetch = mount(url => {
    if (url.endsWith('/issue')) return json({ operation_id: 42, outcomes: [] })
    if (url.includes('page=2')) return pending.promise
    if (url.includes('course_id=4')) return list({ ...cert, serial: 'OTHER', course_title: 'First Aid' })
    return json({ items: [cert], total: 21 })
  }, courses)
  expect(fetch).toHaveBeenCalledOnce()
  expect(fetch.mock.lastCall[0]).toBe('/api/courses')
  await screen.findByText('EAST-8')
  expect(fetch.mock.lastCall[0]).toContain('course_id=3')
  fireEvent.click(screen.getByText('批量签发'))
  await screen.findByText(/批次 #42/)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Alex' } })
  await screen.findByText('EAST-8')
  fireEvent.click(screen.getByText('学员'))
  await screen.findByText('EAST-8')
  fireEvent.click(screen.getByLabelText('下一页'))
  expect(fetch.mock.lastCall[0]).toContain('page=2')
  fireEvent.change(screen.getByLabelText('课程'), { target: { value: '4' } })
  expect(fetch.mock.lastCall[0]).toContain('course_id=4&q=Alex&sort=learner_name&order=asc&page=1')
  await screen.findByText('OTHER')
  await act(async () => pending.resolve(await list()))
  screen.getByText('OTHER')
  expect(screen.queryByText('EAST-8')).toBeNull()
  expect(screen.queryByText(/批次 #42/)).toBeNull()
})

test('全部历史可检索旧证书、查看详情、导出无课程过滤，切课恢复本课最新', async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  URL.createObjectURL = vi.fn(() => 'blob:test')
  URL.revokeObjectURL = vi.fn()
  const old = { ...cert, serial: 'OLD', status: 'revoked' }
  const fetch = mount(url => {
    if (url.includes('/export')) return Promise.resolve(new Response('learner_name'))
    if (url.endsWith('/8')) return json(old)
    if (url.includes('course_id=4')) return json({ items: [], total: 0 })
    if (url.includes('q=OLD')) return list(old)
    return list()
  }, courses)
  await screen.findByText('EAST-8')
  fireEvent.click(screen.getByText('全部历史'))
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'OLD' } })
  await screen.findByText('OLD')
  expect(fetch.mock.lastCall[0]).not.toContain('course_id')
  fireEvent.click(screen.getByText('导出 CSV'))
  await waitFor(() => expect(click).toHaveBeenCalledOnce())
  expect(fetch.mock.lastCall[0]).toBe('/api/certificates/export?q=OLD&sort=issue_date&order=desc')
  fireEvent.click(screen.getByText('详情'))
  const detail = within(screen.getByRole('dialog'))
  await detail.findByText('OLD')
  detail.getByText('已撤销')
  expect(detail.queryByText('撤销证书')).toBeNull()
  fireEvent.change(screen.getByLabelText('课程'), { target: { value: '4' } })
  await screen.findByText('没有匹配的证书')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('本课最新').getAttribute('aria-pressed')).toBe('true')
  expect(fetch.mock.lastCall[0]).toContain('course_id=4&q=OLD')
})

test('已撤销学员重发后，本课最新刷新为新证书', async () => {
  let issued = false
  mount(url => {
    if (url.endsWith('/issue')) {
      issued = true
      return json({ operation_id: 55, outcomes: [
        { learner_id: 1, learner_name: 'Alex Lee', result: 'issued', serial: 'NEW' }
      ] })
    }
    return list(issued ? { ...cert, id: 9, serial: 'NEW' } : { ...cert, status: 'revoked' })
  })
  await screen.findByText('已撤销')
  fireEvent.click(screen.getByText('批量签发'))
  const table = within(screen.getByRole('table'))
  await table.findByText('NEW')
  table.getByText('有效')
  expect(table.queryByText('EAST-8')).toBeNull()
})
