import React, { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown, Award, ChevronLeft, ChevronRight,
  CircleUserRound, Clock3, Download, GraduationCap, Search, X } from 'lucide-react'
import { request, useResource, explain } from './api'

const actors = {
  'alice@east.test': { tenant: 'East', zone: 'Australia/Sydney' },
  'bob@west.test': { tenant: 'West', zone: 'Australia/Perth' }
}

export default function App() {
  const [actor, setActor] = useState('alice@east.test')
  return <>
    <header><div className="wrap bar">
      <div className="brand"><GraduationCap size={31} />培训中心</div>
      <label className="identity">
        <CircleUserRound size={19} />
        <select aria-label="管理员" value={actor} onChange={e => setActor(e.target.value)}>
          {Object.entries(actors).map(([email, { tenant }]) =>
            <option key={email} value={email}>{tenant} · {email}</option>)}
        </select>
      </label>
    </div></header>
    <Console key={actor} actor={actor} />
  </>
}

function Retry({ error, reload }) {
  return <div role="alert">{error} <button className="link" onClick={reload}>重试</button></div>
}

function Issuance({ actor, refresh, courses, course, choose }) {
  const { data, error, reload } = courses
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const [result, setResult] = useState()
  // 未收到明确响应时保留原始意图。切换课程后回到该课程，仍可安全重试。
  const pending = useRef(new Map())
  async function issue() {
    if (busy || !course) return
    const key = pending.current.get(course.id) || crypto.randomUUID()
    pending.current.set(course.id, key)
    setBusy(true)
    setFailure('')
    setResult(null)
    try {
      const response = await request(actor, '/courses/' + course.id + '/issue', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
        body: '{}'
      })
      setResult(await response.json())
      pending.current.delete(course.id)
      refresh()
    } catch (e) {
      setFailure(explain(e))
    } finally {
      setBusy(false)
    }
  }
  return <section aria-label="课程发证" className="card">
    <div className="issue">
      <div className="intro">
        <h2><Award size={22} />批量发证</h2>
        <p>为已完成课程且无有效证书的学员签发。</p>
      </div>
      {error ? <Retry error={error} reload={reload} /> : !course ?
        <span>{data ? '暂无课程' : '正在加载课程…'}</span> :
        <>
          <label className="course">课程
            <select aria-label="课程" value={course.id} disabled={busy}
              onChange={e => { choose(Number(e.target.value)); setFailure(''); setResult(null) }}>
              {data.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
          </label>
          <div className="progress">已完成 <b>{course.completed_count} / {course.total_count}</b>
            <progress value={course.completed_count} max={course.total_count || 1} />
          </div>
          <button className="primary" disabled={busy} onClick={issue}>
            {busy ? '正在签发…' : pending.current.has(course.id) ? '重试本次签发' : '批量签发'}
          </button>
        </>}
    </div>
    {failure && <p role="alert" className="notice">{failure}。重试时将沿用本次请求。</p>}
    {result && <Results result={result} />}
  </section>
}

const reasons = {
  incomplete: '课程未完成', already_certified: '已有有效证书', issue_failed: '签发失败'
}
const labels = { issued: '已签发', skipped: '已跳过', failed: '失败' }

function Results({ result }) {
  const { outcomes, operation_id } = result
  return <details open className="results">
    <summary>批次 #{operation_id} 已完成
      {Object.entries(labels).map(([key, label]) => <span key={key}>
        {label} {outcomes.filter(o => o.result === key).length}</span>)}
    </summary>
    {outcomes.some(o => o.result === 'failed') &&
      <p role="alert">再次点击「批量签发」将以新批次重试，持有有效证书者会跳过。</p>}
    <ul>{outcomes.map(item => <li key={item.learner_id}>
      <strong>{item.learner_name}</strong>
      <span>{labels[item.result]}</span>
      <span>{item.serial || reasons[item.reason]}</span>
    </li>)}</ul>
  </details>
}

const columns = { learner_name: '学员', course_title: '课程', serial: '证书序列号', issue_date: '签发时间' }

function Status({ status }) {
  return <span className={'status ' + status}>{status === 'valid' ? '有效' : '已撤销'}</span>
}

function Console({ actor }) {
  const [query, setQuery] = useState({ q: '', sort: 'issue_date', order: 'desc' })
  const courses = useResource(actor, '/courses')
  const [courseId, setCourseId] = useState()
  const course = courses.data?.find(item => item.id === courseId) ?? courses.data?.[0]
  const [history, setHistory] = useState(false)
  const [revision, setRevision] = useState(0)

  function choose(id) {
    setCourseId(id)
    setHistory(false)
  }

  return <main className="wrap">
    <div className="bar title">
      <h1>证书管理</h1>
      <span><Clock3 size={15} />{actors[actor].tenant} · {actors[actor].zone}</span>
    </div>
    <Issuance actor={actor} courses={courses} course={course} choose={choose}
      refresh={() => setRevision(n => n + 1)} />
    {course && <CertificateList key={history ? 'history' : course.id}
      actor={actor} course={course} history={history} setHistory={setHistory}
      query={query} setQuery={setQuery} revision={revision} />}
  </main>
}

// 切换课程或视图时重建列表，保留查询与排序，丢弃页码、详情及未完成的下载。
function CertificateList({ actor, course, history, setHistory, query, setQuery, revision }) {
  const [page, setPage] = useState(1)
  const [detail, setDetail] = useState()
  const [downloading, setDownloading] = useState(false)
  const [failure, setFailure] = useState('')
  const exporting = useRef()
  useEffect(() => () => exporting.current?.abort(), [])
  const params = new URLSearchParams(history ? query : { course_id: course.id, ...query })
  const list = useResource(actor, '/certificates?' + params + '&page=' + page + '&page_size=20', revision)
  const pages = Math.max(1, Math.ceil((list.data?.total || 0) / 20))

  function update(patch) {
    setQuery({ ...query, ...patch })
    setPage(1)
  }

  async function download() {
    setFailure('')
    setDownloading(true)
    const controller = new AbortController()
    exporting.current = controller
    try {
      const response = await request(actor, '/certificates/export?' + params, { signal: controller.signal })
      const blob = await response.blob()
      if (controller.signal.aborted) return
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = 'certificates.csv'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    } catch (e) {
      if (!controller.signal.aborted) setFailure(explain(e))
    } finally {
      setDownloading(false)
    }
  }

  return <>
    <section className="card" aria-label="证书列表">
      <div role="group" aria-label="证书范围" className="views">
        <button aria-pressed={!history} onClick={() => setHistory(false)}>本课最新</button>
        <button aria-pressed={history} onClick={() => setHistory(true)}>全部历史</button>
        <span>{history ? '本租户所有课程，含历次签发记录' : course.title + ' · 每名学员仅展示最近一次签发'}</span>
      </div>
      <div className="toolbar">
        <h2>证书列表 {list.data && <span className="count">{list.data.total}</span>}</h2>
        <label className="search"><Search size={17} />
          <input type="search" placeholder="搜索学员姓名或序列号" aria-label="搜索学员姓名或序列号"
            value={query.q} onChange={e => update({ q: e.target.value })} />
        </label>
        <button onClick={download} disabled={downloading}>
          <Download size={16} />{downloading ? '导出中…' : '导出 CSV'}
        </button>
      </div>
      {failure && <p className="notice" role="alert">导出失败，{failure}</p>}
      <div className="scroll">
        <table>
          <thead><tr>
            {Object.entries(columns).map(([key, label]) => {
              const active = query.sort === key
              const asc = query.order === 'asc'
              const Icon = active ? (asc ? ArrowUp : ArrowDown) : ArrowUpDown
              return <th key={key} aria-sort={active ? (asc ? 'ascending' : 'descending') : 'none'}>
                <button onClick={() => update({ sort: key, order: active && asc ? 'desc' : 'asc' })}>
                  {label}<Icon size={14} />
                </button>
              </th>
            })}
            <th>状态</th><th>操作</th>
          </tr></thead>
          <tbody>{list.data?.items.map(row => <tr key={row.id}>
            <td><strong>{row.learner_name}</strong></td><td>{row.course_title}</td>
            <td><code>{row.serial}</code></td><td>{row.issue_local}</td>
            <td><Status status={row.status} /></td>
            <td><button className="link" onClick={() => setDetail(row.id)}>详情</button></td>
          </tr>)}</tbody>
        </table>
      </div>
      {!list.data?.items.length && <div className="empty" role="status">
        {list.error ? <Retry {...list} /> : !list.data ? '正在加载证书…' :
          query.q ? '没有匹配的证书' : '暂无证书'}
      </div>}
      <footer>
        <span>每页 20 条</span>
        <button aria-label="上一页" disabled={page <= 1 || !list.data} onClick={() => setPage(page - 1)}>
          <ChevronLeft size={16} /></button>
        第 {page} / {pages} 页
        <button aria-label="下一页" disabled={page >= pages} onClick={() => setPage(page + 1)}>
          <ChevronRight size={16} /></button>
      </footer>
    </section>
    {detail && <Detail actor={actor} id={detail} refresh={list.reload} close={() => setDetail(null)} />}
  </>
}

function Detail({ actor, id, refresh, close }) {
  const dialog = useRef()
  useEffect(() => { dialog.current.showModal() }, [])
  const path = '/certificates/' + id
  const { data, error, reload } = useResource(actor, path)
  const [updated, setUpdated] = useState()
  const [failure, setFailure] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const row = updated || data

  async function revoke() {
    setBusy(true)
    setFailure('')
    try {
      const response = await request(actor, path + '/revoke', { method: 'POST' })
      setUpdated(await response.json())
      refresh()
    } catch (e) {
      setFailure(explain(e))
    } finally {
      setBusy(false)
      setConfirm(false)
    }
  }

  return <dialog ref={dialog} aria-label="证书详情" onClose={close}
    onCancel={e => { if (busy) e.preventDefault() }}>
    <div className="bar">
      <h2>证书详情</h2>
      <button className="link" aria-label="关闭" disabled={busy} onClick={() => dialog.current.close()}>
        <X size={20} />
      </button>
    </div>
    {error ? <Retry error={error} reload={reload} /> : !row ? '正在加载详情…' :
      <>
        <dl>
          <dt>学员</dt><dd>{row.learner_name}</dd>
          <dt>课程</dt><dd>{row.course_title}</dd>
          <dt>证书序列号</dt><dd><code>{row.serial}</code></dd>
          <dt>签发时间</dt><dd>{row.issue_local} · {actors[actor].zone}</dd>
          <dt>状态</dt><dd><Status status={row.status} /></dd>
        </dl>
        {failure && <p role="alert">{failure}</p>}
        {row.status === 'valid' && (confirm ? <>
          <p role="alert">确认撤销这张证书？原证书将失效，可通过批量签发重新发证。</p>
          <div className="actions">
            <button disabled={busy} onClick={() => setConfirm(false)}>取消</button>
            <button className="danger" disabled={busy} onClick={revoke}>{busy ? '撤销中…' : '确认撤销'}</button>
          </div>
        </> : <button className="danger" onClick={() => setConfirm(true)}>撤销证书</button>)}
      </>}
  </dialog>
}
