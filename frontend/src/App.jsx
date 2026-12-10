import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { api, errorMessage, extractErrorDetail, TOKEN_KEY } from './api'

const PAGE_STORAGE_KEY = 'ivd_active_page'
const JOB_STORAGE_KEY = 'ivd_selected_job_id'
const ACTIVE_STATUSES = new Set(['queued', 'validating', 'processing'])

function Login({ onLogin }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const { data } = await api.post('/auth/login', { email, password })
      localStorage.setItem(TOKEN_KEY, data.access_token)
      onLogin(data.user)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login-wrap">
      <form className="panel login" onSubmit={submit}>
        <div className="brand-mark">IV</div>
        <h1>Industry Validation</h1>
        <p className="muted">Sign in to your company workspace</p>
        <label>
          Email
          <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password
          <input type="password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <p className="error">{error}</p>}
        <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </main>
  )
}

export default function App() {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  const [page, setPage] = useState(() => localStorage.getItem(PAGE_STORAGE_KEY) || 'dashboard')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    localStorage.setItem(PAGE_STORAGE_KEY, page)
  }, [page])

  useEffect(() => {
    function handleUnauthorized() {
      localStorage.removeItem(TOKEN_KEY)
      setUser(null)
    }
    window.addEventListener('ivd:unauthorized', handleUnauthorized)
    return () => window.removeEventListener('ivd:unauthorized', handleUnauthorized)
  }, [])

  useEffect(() => {
    const token = localStorage.getItem(TOKEN_KEY)
    if (!token) {
      setLoading(false)
      return
    }
    api
      .get('/auth/me')
      .then((r) => {
        setUser(r.data)
        if (page === 'admin' && r.data?.role !== 'admin') {
          setPage('dashboard')
        }
      })
      .catch((err) => {
        if (err?.response?.status === 401 || err?.response?.status === 403) {
          localStorage.removeItem(TOKEN_KEY)
          setUser(null)
        } else {
          setNotice(errorMessage(err))
        }
      })
      .finally(() => setLoading(false))
  }, [])

  function logout() {
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(JOB_STORAGE_KEY)
    setUser(null)
    setPage('dashboard')
  }

  if (loading) return <div className="center">Loading workspace…</div>
  if (!user) return <Login onLogin={setUser} />

  const effectivePage = page === 'admin' && user.role !== 'admin' ? 'dashboard' : page

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark small">IV</span>
          <div>
            <b>Industry Validation</b>
            <small>Internal workspace</small>
          </div>
        </div>
        <nav>
          <button
            className={effectivePage === 'dashboard' ? 'nav active' : 'nav'}
            onClick={() => setPage('dashboard')}
          >
            ▦ &nbsp; Dashboard
          </button>
          <button
            className={effectivePage === 'settings' ? 'nav active' : 'nav'}
            onClick={() => setPage('settings')}
          >
            ⚙ &nbsp; API Settings
          </button>
          {user.role === 'admin' && (
            <button
              className={effectivePage === 'admin' ? 'nav active' : 'nav'}
              onClick={() => setPage('admin')}
            >
              ♙ &nbsp; Admin Console
            </button>
          )}
        </nav>
        <div className="sidebar-bottom">
          <div className="user-chip">
            <b>{user.full_name}</b>
            <small>{user.role}</small>
          </div>
          <button className="ghost full" onClick={logout}>
            Sign out
          </button>
        </div>
      </aside>
      <main className="main">
        <header className="topbar">
          <div>
            <span className="muted">Workspace / </span>
            {effectivePage === 'dashboard'
              ? 'Dashboard'
              : effectivePage === 'settings'
                ? 'API Settings'
                : 'Admin Console'}
          </div>
          <span className="role-pill">{user.role}</span>
        </header>
        {notice && (
          <div className="notice" onClick={() => setNotice('')}>
            {notice}　×
          </div>
        )}
        {effectivePage === 'dashboard' && (
          <Dashboard notify={setNotice} onOpenSettings={() => setPage('settings')} />
        )}
        {effectivePage === 'settings' && <Settings notify={setNotice} />}
        {effectivePage === 'admin' && user.role === 'admin' && <Admin notify={setNotice} />}
      </main>
    </div>
  )
}

function Dashboard({ notify, onOpenSettings }) {
  const [keywords, setKeywords] = useState('')
  const [file, setFile] = useState(null)
  const [emailColumn, setEmailColumn] = useState('')
  const [analyzing, setAnalyzing] = useState(false)
  const [analysis, setAnalysis] = useState(null)
  const [analysisError, setAnalysisError] = useState(null)
  const [showIssues, setShowIssues] = useState(false)
  const [jobs, setJobs] = useState([])
  const [selected, setSelected] = useState(null)
  const [status, setStatus] = useState('all')
  const [results, setResults] = useState([])
  const [searchText, setSearchText] = useState('')
  const [researchFilter, setResearchFilter] = useState('all')
  const [resultsPage, setResultsPage] = useState(1)
  const PAGE_SIZE = 100
  const [busy, setBusy] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [exporting, setExporting] = useState(false)

  const selectJob = useCallback((job) => {
    setSelected(job)
    if (job?.id) {
      localStorage.setItem(JOB_STORAGE_KEY, job.id)
    }
  }, [])

  const loadJobs = useCallback(async () => {
    try {
      const { data } = await api.get('/validation/jobs')
      setJobs(data)
      if (!data.length) return
      const savedId = localStorage.getItem(JOB_STORAGE_KEY)
      setSelected((prev) => {
        const targetId = prev?.id || savedId
        if (targetId) {
          const found = data.find((j) => j.id === targetId)
          if (found) return found
        }
        const active = data.find((j) => ACTIVE_STATUSES.has(j.status))
        const chosen = active || data[0]
        localStorage.setItem(JOB_STORAGE_KEY, chosen.id)
        return chosen
      })
    } catch (err) {
      notify(errorMessage(err))
    }
  }, [notify])

  useEffect(() => {
    loadJobs()
  }, [loadJobs])

  const selectedId = selected?.id
  const selectedStatus = selected?.status

  useEffect(() => {
    if (!selectedId) {
      setResults([])
      return
    }
    let alive = true
    async function fetchSelected() {
      try {
        const [jobRes, resRes] = await Promise.all([
          api.get(`/validation/jobs/${selectedId}`),
          api.get(`/validation/jobs/${selectedId}/results`, {
            params: { result_status: status },
          }),
        ])
        if (!alive) return
        setSelected(jobRes.data)
        setResults(resRes.data)
        setJobs((prev) => prev.map((j) => (j.id === jobRes.data.id ? jobRes.data : j)))
      } catch (err) {
        if (alive) notify(errorMessage(err))
      }
    }
    fetchSelected()

    if (!ACTIVE_STATUSES.has(selectedStatus)) {
      return () => {
        alive = false
      }
    }
    const timer = setInterval(fetchSelected, 2000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [selectedId, selectedStatus, status, notify])

  async function runAnalyze(targetFile, columnOverride = '') {
    if (!targetFile) {
      setAnalysis(null)
      setAnalysisError(null)
      return
    }
    setAnalyzing(true)
    setAnalysisError(null)
    try {
      const form = new FormData()
      form.append('file', targetFile)
      if (columnOverride) {
        form.append('email_column', columnOverride)
      }
      const { data } = await api.post('/validation/analyze', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      setAnalysis(data)
      setEmailColumn(data.summary.email_column || '')
      setShowIssues(false)
    } catch (err) {
      const detail = extractErrorDetail(err)
      setAnalysis(null)
      setAnalysisError({
        message: errorMessage(err),
        summary: detail?.summary || null,
        issues: detail?.issues || [],
      })
    } finally {
      setAnalyzing(false)
    }
  }

  function handleFileSelect(e) {
    const picked = e.target.files?.[0] || null
    setFile(picked)
    setEmailColumn('')
    runAnalyze(picked, '')
  }

  function handleColumnChange(e) {
    const col = e.target.value
    setEmailColumn(col)
    if (file) {
      runAnalyze(file, col)
    }
  }

  async function upload(e) {
    e.preventDefault()
    if (!file) {
      notify('Choose a CSV, TXT or Excel file first.')
      return
    }
    const terms = keywords
      .split(/[\n,;]+/)
      .map((x) => x.trim())
      .filter(Boolean)
    if (!terms.length) {
      notify('Enter at least one industry keyword or service.')
      return
    }
    setBusy(true)
    try {
      const form = new FormData()
      form.append('file', file)
      form.append('keywords', JSON.stringify(terms))
      if (emailColumn) {
        form.append('email_column', emailColumn)
      }
      const { data } = await api.post('/validation/jobs', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      notify('Validation job queued.')
      setFile(null)
      setAnalysis(null)
      setAnalysisError(null)
      setEmailColumn('')
      e.target.reset()
      const jobRes = await api.get(`/validation/jobs/${data.job_id}`)
      selectJob(jobRes.data)
      await loadJobs()
    } catch (err) {
      notify(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function retrySelected() {
    if (!selected?.id) return
    setRetrying(true)
    try {
      const { data } = await api.post(`/validation/jobs/${selected.id}/retry`)
      selectJob(data)
      setJobs((prev) => prev.map((j) => (j.id === data.id ? data : j)))
      notify('Validation job resumed.')
    } catch (err) {
      notify(errorMessage(err))
    } finally {
      setRetrying(false)
    }
  }

  async function exportXlsx(exportStatus = status) {
    if (!selected?.id) return
    setExporting(true)
    try {
      const response = await api.get(`/validation/jobs/${selected.id}/export`, {
        params: { result_status: exportStatus },
        responseType: 'blob',
      })
      const blob = new Blob([response.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      const url = window.URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      const suffix = exportStatus === 'all' ? 'all' : exportStatus
      link.download = `validation-results-${suffix}-${selected.id}.xlsx`
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch (err) {
      notify(errorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  const filteredResults = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    return results.filter((r) => {
      if (researchFilter !== 'all' && (r.research_status || '') !== researchFilter) {
        return false
      }
      if (!q) return true
      return [
        r.email,
        r.domain,
        r.company_name,
        r.industry,
        r.reason,
        (r.matched_keywords || []).join(' '),
      ]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q))
    })
  }, [results, searchText, researchFilter])

  const totalResultPages = Math.max(1, Math.ceil(filteredResults.length / PAGE_SIZE))
  const safeResultPage = Math.min(resultsPage, totalResultPages)
  const pagedResults = useMemo(() => {
    const start = (safeResultPage - 1) * PAGE_SIZE
    return filteredResults.slice(start, start + PAGE_SIZE)
  }, [filteredResults, safeResultPage])

  useEffect(() => {
    setResultsPage(1)
  }, [selectedId, status, searchText, researchFilter])

  const matching = selected?.matching_count || 0
  const non = selected?.non_matching_count || 0
  const review = selected?.review_count || 0
  const percent = selected?.percent ?? (selected?.total_count ? (selected.processed_count / selected.total_count) * 100 : 0)
  const canStart =
    Boolean(file) &&
    Boolean(analysis?.summary?.valid_unique > 0) &&
    Boolean(analysis?.api_key_configured) &&
    !analyzing &&
    !busy

  return (
    <div className="content">
      <div className="page-heading">
        <div>
          <p className="eyebrow">COMPANY INTELLIGENCE</p>
          <h1>Industry Validation Dashboard</h1>
          <p className="muted">
            Upload any email spreadsheet or text list (CSV, TXT, XLSX, XLSM, XLS), preview detected issues, and classify company domains in real-time batches.
          </p>
        </div>
      </div>

      <div className="grid-two">
        <form className="panel" onSubmit={upload}>
          <div className="section-title">
            <div>
              <h2>New validation</h2>
              <p className="muted">Add target industries and analyze your spreadsheet.</p>
            </div>
            <span className="step">01</span>
          </div>
          <label>
            Industry keywords / services
            <textarea
              rows="3"
              value={keywords}
              onChange={(e) => setKeywords(e.target.value)}
              placeholder="One keyword or service per line (or comma-separated)"
            />
          </label>
          <label className="upload-box">
            <span className="upload-icon">⇧</span>
            <b>{file ? file.name : 'Upload email list or spreadsheet'}</b>
            <small>CSV, TXT, XLSX, XLSM or XLS · any row count · bad rows are reported, not fatal</small>
            <input type="file" accept=".csv,.txt,.xlsx,.xlsm,.xls" onChange={handleFileSelect} />
          </label>

          {analyzing && <p className="muted">Analyzing spreadsheet…</p>}

          {analysisError && (
            <div className="alert-box error-box">
              <p className="error">
                <b>Sheet analysis failed:</b> {analysisError.message}
              </p>
              {analysisError.issues?.length > 0 && (
                <ul className="issue-preview">
                  {analysisError.issues.slice(0, 5).map((iss, idx) => (
                    <li key={idx}>
                      Row {iss.row} ({iss.type}): {iss.value || '—'} — {iss.reason}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {analysis?.summary && (
            <div className="summary-card">
              <div className="summary-header">
                <b>Sheet analysis summary</b>
                <span className="muted small-text">
                  {analysis.summary.has_header ? 'Header detected' : 'Headerless sheet'}
                </span>
              </div>

              <label className="compact-label">
                Email column
                <select value={emailColumn} onChange={handleColumnChange} disabled={analyzing}>
                  {analysis.summary.columns.map((col) => (
                    <option key={col} value={col}>
                      {col}
                    </option>
                  ))}
                </select>
              </label>

              <div className="summary-grid">
                <div><span>Total rows</span><b>{analysis.summary.total_rows}</b></div>
                <div><span>Valid unique</span><b>{analysis.summary.valid_unique}</b></div>
                <div><span>Invalid</span><b>{analysis.summary.invalid_count}</b></div>
                <div><span>Duplicates</span><b>{analysis.summary.duplicate_count}</b></div>
                <div><span>Blanks</span><b>{analysis.summary.blank_count}</b></div>
                <div><span>Generic providers</span><b>{analysis.summary.generic_count}</b></div>
                <div><span>Unique domains</span><b>{analysis.summary.unique_domains}</b></div>
                <div>
                  <span>Est. AI batches</span>
                  <b>{analysis.summary.estimated_batches}</b>
                </div>
              </div>

              {analysis.summary.sample?.length > 0 && (
                <p className="hint">Sample: {analysis.summary.sample.join(', ')}</p>
              )}

              {analysis.issues?.length > 0 && (
                <div className="issues-section">
                  <button
                    type="button"
                    className="ghost small-btn"
                    onClick={() => setShowIssues((v) => !v)}
                  >
                    {showIssues ? 'Hide' : 'Show'} sheet issues ({analysis.issues.length}
                    {analysis.issues_truncated ? '+' : ''})
                  </button>
                  {showIssues && (
                    <div className="issues-list">
                      <table>
                        <thead>
                          <tr>
                            <th>Row</th>
                            <th>Type</th>
                            <th>Value</th>
                            <th>Reason</th>
                          </tr>
                        </thead>
                        <tbody>
                          {analysis.issues.map((iss, idx) => (
                            <tr key={idx}>
                              <td>{iss.row}</td>
                              <td>{iss.type}</td>
                              <td>{iss.value || '—'}</td>
                              <td>{iss.reason}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      {analysis.issues_truncated && (
                        <p className="hint">Showing first {analysis.issues.length} issues.</p>
                      )}
                    </div>
                  )}
                </div>
              )}

              {!analysis.api_key_configured && (
                <div className="alert-box warn-box">
                  <p>
                    No OpenAI API key is configured for your account.{' '}
                    <button type="button" className="link-btn" onClick={onOpenSettings}>
                      Go to API Settings
                    </button>{' '}
                    to save your key before starting validation.
                  </p>
                </div>
              )}
            </div>
          )}

          <button disabled={!canStart}>
            {busy ? 'Starting validation…' : 'Start validation'}
          </button>
          <p className="hint">
            Domains are deduplicated and processed in batches of {analysis?.summary?.batch_size || 25} using your own API key.
          </p>
        </form>

        <div className="panel">
          <div className="section-title">
            <div>
              <h2>Selected job</h2>
              <p className="muted">
                {selected?.source_filename ? `${selected.source_filename} · ` : ''}
                Live validation progress
              </p>
            </div>
            <span className="step">02</span>
          </div>
          {selected ? (
            <>
              <div className="job-meta">
                <span className={`status ${selected.status}`}>{selected.status}</span>
                <span className="muted small-text">
                  {selected.stage ? `Stage: ${selected.stage} · ` : ''}
                  {new Date(selected.created_at).toLocaleString()}
                </span>
              </div>
              {selected.keywords?.length > 0 && (
                <p className="job-keywords">
                  <b>Job keywords:</b> {(selected.keywords || []).join(', ')}
                </p>
              )}
              <div className="progress">
                <span style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} />
              </div>
              <p className="muted small-text">
                {selected.processed_count} of {selected.total_count} processed ({percent}%) · Batch{' '}
                {selected.completed_batches || 0} / {selected.total_batches || 0}
                {selected.pending_count > 0 ? ` · ${selected.pending_count} pending` : ''}
              </p>
              <div className="stats">
                <button className="stat match" onClick={() => setStatus('matching')}>
                  <b>{matching}</b>
                  <span>Matching</span>
                  <small>View details →</small>
                </button>
                <button className="stat nonmatch" onClick={() => setStatus('non_matching')}>
                  <b>{non}</b>
                  <span>Non-matching</span>
                  <small>View details →</small>
                </button>
                <button className="stat review" onClick={() => setStatus('needs_review')}>
                  <b>{review}</b>
                  <span>Uncertain</span>
                  <small>View details →</small>
                </button>
              </div>
              {selected.error_message && (
                <div className="alert-box error-box">
                  <p className="error">{selected.error_message}</p>
                </div>
              )}
              {(selected.status === 'partial' || selected.status === 'failed') && (
                <button
                  type="button"
                  className="retry-btn"
                  disabled={retrying}
                  onClick={retrySelected}
                >
                  {retrying ? 'Retrying…' : 'Retry unfinished domains'}
                </button>
              )}
            </>
          ) : (
            <div className="empty">No validation jobs yet. Upload your first spreadsheet.</div>
          )}
        </div>
      </div>

      <section className="panel results-panel">
        <div className="section-title">
          <div>
            <h2>Company results</h2>
            <p className="muted">Inspect matched, non-matching, and uncertain records, or export to Excel.</p>
          </div>
          <div className="toolbar-actions">
            <select
              value={selected?.id || ''}
              onChange={(e) => selectJob(jobs.find((j) => j.id === e.target.value) || null)}
            >
              <option value="">Select a job</option>
              {jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.source_filename ? `${j.source_filename} · ` : ''}
                  {new Date(j.created_at).toLocaleString()} · {j.status}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!selected?.id || !matching || exporting}
              onClick={() => exportXlsx('matching')}
            >
              {exporting ? 'Exporting…' : `Export Matching (${matching})`}
            </button>
            <button
              type="button"
              className="ghost"
              disabled={!selected?.id || exporting}
              onClick={() => exportXlsx(status)}
            >
              {exporting ? 'Exporting…' : 'Export current tab (.xlsx)'}
            </button>
          </div>
        </div>

        <div className="tabs">
          {[
            ['all', 'All'],
            ['matching', 'Matching'],
            ['non_matching', 'Non-matching'],
            ['needs_review', 'Uncertain'],
          ].map(([v, l]) => (
            <button
              key={v}
              className={status === v ? 'tab active' : 'tab'}
              onClick={() => setStatus(v)}
            >
              {l}
            </button>
          ))}
        </div>

        <div className="filters-row">
          <input
            type="search"
            placeholder="Search email, company, domain, industry, reason…"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
          <select value={researchFilter} onChange={(e) => setResearchFilter(e.target.value)}>
            <option value="all">All research statuses</option>
            <option value="fetched">Website fetched</option>
            <option value="website_unavailable">Website unavailable</option>
            <option value="generic_email_provider">Generic provider</option>
            <option value="error">Error</option>
          </select>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Email</th>
                <th>Company</th>
                <th>Domain</th>
                <th>Industry</th>
                <th>Classification</th>
                <th>Matched keywords</th>
                <th>Confidence</th>
                <th>Research status</th>
                <th>Reason / evidence</th>
              </tr>
            </thead>
            <tbody>
              {pagedResults.map((r) => (
                <tr key={r.id}>
                  <td>{r.email}</td>
                  <td>{r.company_name || '—'}</td>
                  <td>{r.domain}</td>
                  <td>{r.industry || 'Unknown'}</td>
                  <td>
                    <span className={`status ${r.result_status}`}>
                      {r.result_status === 'needs_review'
                        ? 'Uncertain'
                        : r.result_status === 'non_matching'
                          ? 'Non-matching'
                          : r.result_status}
                    </span>
                  </td>
                  <td>{(r.matched_keywords || []).join(', ') || '—'}</td>
                  <td>{Math.round((Number(r.confidence) || 0) * 100)}%</td>
                  <td>{r.research_status || 'pending'}</td>
                  <td className="reason">{r.reason || 'Pending'}</td>
                </tr>
              ))}
              {!pagedResults.length && (
                <tr>
                  <td colSpan="9" className="empty">
                    No records match the current filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {filteredResults.length > PAGE_SIZE && (
          <div className="pagination-bar">
            <span className="muted small-text">
              Showing {(safeResultPage - 1) * PAGE_SIZE + 1}–
              {Math.min(safeResultPage * PAGE_SIZE, filteredResults.length)} of{' '}
              {filteredResults.length}
            </span>
            <div className="key-actions">
              <button
                type="button"
                className="ghost small-btn"
                disabled={safeResultPage <= 1}
                onClick={() => setResultsPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <span className="muted small-text">
                Page {safeResultPage} / {totalResultPages}
              </span>
              <button
                type="button"
                className="ghost small-btn"
                disabled={safeResultPage >= totalResultPages}
                onClick={() => setResultsPage((p) => Math.min(totalResultPages, p + 1))}
              >
                Next
              </button>
            </div>
          </div>
        )}
      </section>

      <section className="panel history">
        <h2>Previous uploads</h2>
        {jobs.map((j) => (
          <button className="history-row" key={j.id} onClick={() => selectJob(j)}>
            <span>
              {j.source_filename || new Date(j.created_at).toLocaleString()}
              {j.keywords?.length ? ` · [${j.keywords.join(', ')}]` : ''}
            </span>
            <span>
              {j.processed_count}/{j.total_count} records · Batch {j.completed_batches || 0}/
              {j.total_batches || 0}
            </span>
            <span className={`status ${j.status}`}>{j.status}</span>
            <span>
              {j.matching_count} matching · {j.non_matching_count} non-matching · {j.review_count}{' '}
              uncertain
            </span>
          </button>
        ))}
        {!jobs.length && <p className="muted">No previous jobs.</p>}
      </section>
    </div>
  )
}

function Settings({ notify }) {
  const [key, setKey] = useState('')
  const [statusInfo, setStatusInfo] = useState(null)
  const [loadingStatus, setLoadingStatus] = useState(true)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const refreshStatus = useCallback(async () => {
    setLoadingStatus(true)
    setError('')
    try {
      const { data } = await api.get('/auth/api-key/status')
      setStatusInfo(data)
      if (!data.configured) {
        setEditing(true)
      }
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setLoadingStatus(false)
    }
  }, [])

  useEffect(() => {
    refreshStatus()
  }, [refreshStatus])

  async function save(e) {
    e.preventDefault()
    const cleaned = key.trim()
    if (!cleaned) return
    setBusy(true)
    setError('')
    try {
      await api.put('/auth/api-key', { api_key: cleaned })
      setKey('')
      setEditing(false)
      await refreshStatus()
      notify('API key validated and saved.')
    } catch (err) {
      const msg = errorMessage(err)
      setError(msg)
      notify(msg)
    } finally {
      setBusy(false)
    }
  }

  async function removeKey() {
    setBusy(true)
    setError('')
    try {
      await api.delete('/auth/api-key')
      setKey('')
      setEditing(true)
      await refreshStatus()
      notify('API key removed.')
    } catch (err) {
      const msg = errorMessage(err)
      setError(msg)
      notify(msg)
    } finally {
      setBusy(false)
    }
  }

  const configured = Boolean(statusInfo?.configured)

  return (
    <div className="content narrow">
      <div className="page-heading">
        <div>
          <p className="eyebrow">PERSONAL CONFIGURATION</p>
          <h1>API Settings</h1>
          <p className="muted">Your key is encrypted at rest and used only for your validation jobs.</p>
        </div>
      </div>

      <div className="panel">
        <h2>OpenAI API key</h2>
        <p className="muted">The backend validates your key with OpenAI and encrypts it before storing.</p>

        {loadingStatus ? (
          <div className="key-state">Checking saved API key status…</div>
        ) : configured ? (
          <div className="key-state key-saved-row">
            <div>
              <span className="dot green" />
              <b>API key saved {statusInfo.masked}</b>
              {statusInfo.updated_at && (
                <small className="muted">
                  {' '}
                  · Updated {new Date(statusInfo.updated_at).toLocaleString()}
                </small>
              )}
            </div>
            <div className="key-actions">
              <button
                type="button"
                className="ghost small-btn"
                disabled={busy}
                onClick={() => setEditing((v) => !v)}
              >
                {editing ? 'Cancel' : 'Replace'}
              </button>
              <button
                type="button"
                className="ghost danger small-btn"
                disabled={busy}
                onClick={removeKey}
              >
                Remove
              </button>
            </div>
          </div>
        ) : (
          <div className="key-state">
            <span className="dot" />
            {statusInfo?.needs_resave
              ? 'Stored API key could not be decrypted. Please re-save your API key.'
              : 'No API key configured.'}
          </div>
        )}

        {error && <p className="error">{error}</p>}

        {(!configured || editing) && (
          <form onSubmit={save}>
            <label>
              {configured ? 'New API key' : 'API key'}
              <input
                type="password"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                placeholder="sk-…"
                minLength="20"
                required
                autoComplete="off"
              />
            </label>
            <button disabled={busy || !key.trim()}>
              {busy ? 'Validating…' : configured ? 'Validate and replace key' : 'Validate and save key'}
            </button>
          </form>
        )}
        <p className="hint">
          Only a masked suffix is shown after saving. Never share your personal key across accounts.
        </p>
      </div>
    </div>
  )
}

function Admin({ notify }) {
  const [users, setUsers] = useState([])
  const [jobs, setJobs] = useState([])
  const [form, setForm] = useState({ email: '', full_name: '', password: '', role: 'user' })
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const [usersRes, jobsRes] = await Promise.all([api.get('/admin/users'), api.get('/admin/jobs')])
      setUsers(usersRes.data)
      setJobs(jobsRes.data)
    } catch (err) {
      notify(errorMessage(err))
    }
  }, [notify])

  useEffect(() => {
    load()
  }, [load])

  async function create(e) {
    e.preventDefault()
    setBusy(true)
    try {
      await api.post('/admin/users', form)
      setForm({ email: '', full_name: '', password: '', role: 'user' })
      notify('User created successfully.')
      load()
    } catch (err) {
      notify(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  async function toggle(u) {
    try {
      await api.patch(`/admin/users/${u.id}/status`, null, { params: { is_active: !u.is_active } })
      load()
    } catch (err) {
      notify(errorMessage(err))
    }
  }

  const userEmailById = useMemo(() => {
    const map = {}
    users.forEach((u) => {
      map[u.id] = u.email
    })
    return map
  }, [users])

  return (
    <div className="content">
      <div className="page-heading">
        <div>
          <p className="eyebrow">ADMINISTRATION</p>
          <h1>Admin Console</h1>
          <p className="muted">Create internal accounts and monitor all validation jobs.</p>
        </div>
      </div>

      <div className="grid-two">
        <form className="panel" onSubmit={create}>
          <h2>Create user</h2>
          <label>
            Full name
            <input
              required
              value={form.full_name}
              onChange={(e) => setForm({ ...form, full_name: e.target.value })}
            />
          </label>
          <label>
            Email
            <input
              type="email"
              required
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
            />
          </label>
          <label>
            Temporary password
            <input
              type="password"
              minLength="10"
              required
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
            />
          </label>
          <label>
            Role
            <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              <option value="user">User</option>
              <option value="admin">Admin</option>
            </select>
          </label>
          <button disabled={busy}>{busy ? 'Creating…' : 'Create account'}</button>
        </form>

        <section className="panel">
          <div className="section-title">
            <h2>Accounts</h2>
            <span className="count">{users.length} total</span>
          </div>
          <div className="user-list">
            {users.map((u) => (
              <div className="user-row" key={u.id}>
                <div>
                  <b>{u.full_name}</b>
                  <small>
                    {u.email} · {u.role}
                  </small>
                </div>
                <button className="ghost" onClick={() => toggle(u)}>
                  {u.is_active ? 'Deactivate' : 'Activate'}
                </button>
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className="panel results-panel">
        <div className="section-title">
          <div>
            <h2>All validation jobs</h2>
            <p className="muted">System-wide job status, batch progress, and counts.</p>
          </div>
          <span className="count">{jobs.length} total</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>User</th>
                <th>File</th>
                <th>Status</th>
                <th>Stage</th>
                <th>Progress</th>
                <th>Batches</th>
                <th>Matching</th>
                <th>Non-matching</th>
                <th>Uncertain</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <tr key={j.id}>
                  <td>{userEmailById[j.user_id] || j.user_id}</td>
                  <td>{j.source_filename || '—'}</td>
                  <td>
                    <span className={`status ${j.status}`}>{j.status}</span>
                  </td>
                  <td>{j.stage || '—'}</td>
                  <td>
                    {j.processed_count}/{j.total_count} ({j.percent ?? 0}%)
                  </td>
                  <td>
                    {j.completed_batches || 0}/{j.total_batches || 0}
                  </td>
                  <td>{j.matching_count}</td>
                  <td>{j.non_matching_count}</td>
                  <td>{j.review_count}</td>
                  <td>{new Date(j.created_at).toLocaleString()}</td>
                </tr>
              ))}
              {!jobs.length && (
                <tr>
                  <td colSpan="10" className="empty">
                    No validation jobs have been created yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
