import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import {
  apiRequest,
  parseLiveEvent,
} from './api'
import type {
  AuthResponse,
  Ball,
  BallListResponse,
  ChatMessage,
  LeaderboardResponse,
  Match,
  User,
} from './api'
import './App.css'

type ServiceState = 'checking' | 'ready' | 'error'
type LiveState = 'connecting' | 'connected' | 'reconnecting'
type AuthMode = 'login' | 'signup'

interface AuthSession {
  token: string
  user: User
}

interface CommentaryLine {
  text: string
  ai: boolean
}

interface PredictionTarget {
  loopNo: number
  innings: number
  over: number
}

interface BrowserSpeechRecognition extends EventTarget {
  continuous: boolean
  interimResults: boolean
  lang: string
  onend: ((event: Event) => void) | null
  onerror: ((event: SpeechRecognitionErrorEvent) => void) | null
  onresult: ((event: SpeechRecognitionEvent) => void) | null
  start(): void
}

interface BrowserSpeechRecognitionConstructor {
  new (): BrowserSpeechRecognition
}

type SpeechWindow = Window & {
  SpeechRecognition?: BrowserSpeechRecognitionConstructor
  webkitSpeechRecognition?: BrowserSpeechRecognitionConstructor
}

function updateCommentary(
  current: Record<number, CommentaryLine>,
  seq: number,
  line: CommentaryLine,
  latestSeq: number,
): Record<number, CommentaryLine> {
  const updated = { ...current, [seq]: line }
  const earliestRetained = Math.max(seq, latestSeq) - 600
  for (const key of Object.keys(updated)) {
    if (Number(key) < earliestRetained) {
      delete updated[Number(key)]
    }
  }
  return updated
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong.'
}

function isHealth(value: unknown): value is { status: 'ok' } {
  return (
    typeof value === 'object' &&
    value !== null &&
    'status' in value &&
    value.status === 'ok'
  )
}

function nextPredictionTarget(balls: Ball[]): PredictionTarget {
  const latest = balls[balls.length - 1]
  if (!latest) {
    return { loopNo: 0, innings: 1, over: 1 }
  }
  if (latest.over < 20) {
    return {
      loopNo: latest.loop_no,
      innings: latest.innings,
      over: latest.over + 1,
    }
  }
  if (latest.innings === 1) {
    return { loopNo: latest.loop_no, innings: 2, over: 1 }
  }
  return { loopNo: latest.loop_no + 1, innings: 1, over: 1 }
}

function formatOvers(legalBalls: number): string {
  return `${Math.floor(legalBalls / 6)}.${legalBalls % 6}`
}

function App() {
  const [serviceState, setServiceState] = useState<ServiceState>('checking')
  const [serviceError, setServiceError] = useState('')
  const [matches, setMatches] = useState<Match[]>([])
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null)
  const [matchesLoading, setMatchesLoading] = useState(true)
  const [balls, setBalls] = useState<Ball[]>([])
  const [chats, setChats] = useState<ChatMessage[]>([])
  const [commentary, setCommentary] = useState<Record<number, CommentaryLine>>({})
  const [liveState, setLiveState] = useState<LiveState>('connecting')
  const [liveError, setLiveError] = useState('')
  const [auth, setAuth] = useState<AuthSession | null>(null)
  const [authMode, setAuthMode] = useState<AuthMode>('login')
  const [authName, setAuthName] = useState('')
  const [authEmail, setAuthEmail] = useState('')
  const [authPassword, setAuthPassword] = useState('')
  const [authBusy, setAuthBusy] = useState(false)
  const [authError, setAuthError] = useState('')
  const [chatText, setChatText] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [chatError, setChatError] = useState('')
  const [askQuestion, setAskQuestion] = useState('')
  const [askAnswer, setAskAnswer] = useState('')
  const [askBusy, setAskBusy] = useState(false)
  const [askError, setAskError] = useState('')
  const [speechSupported, setSpeechSupported] = useState(false)
  const [speechListening, setSpeechListening] = useState(false)
  const [speechError, setSpeechError] = useState('')
  const [predictionBucket, setPredictionBucket] = useState('0-5')
  const [predictionMessage, setPredictionMessage] = useState('')
  const [predictionError, setPredictionError] = useState('')
  const [predictionBusy, setPredictionBusy] = useState(false)
  const [leaderboard, setLeaderboard] = useState<
    LeaderboardResponse['entries']
  >([])
  const [leaderboardError, setLeaderboardError] = useState('')
  const [simulateMessage, setSimulateMessage] = useState('')
  const cursorRef = useRef(0)
  const activeMatch = matches.find((match) => match.id === selectedMatchId) ?? null

  const loadMatches = useCallback(async () => {
    const health = await apiRequest<unknown>('/api/health')
    if (!isHealth(health)) {
      throw new Error('The live service returned an unexpected health response.')
    }
    return apiRequest<Match[]>('/api/matches')
  }, [])

  const applyMatches = useCallback((availableMatches: Match[]) => {
    setMatches(availableMatches)
    if (availableMatches.length === 0) {
      setLeaderboard([])
      setLeaderboardError('')
    }
    setSelectedMatchId((current) => {
      if (current && availableMatches.some((match) => match.id === current)) {
        return current
      }
      return (
        availableMatches.find((match) => match.id === 'demo')?.id ??
        availableMatches[0]?.id ??
        null
      )
    })
  }, [])

  useEffect(() => {
    let active = true
    const refresh = async () => {
      try {
        const availableMatches = await loadMatches()
        if (!active) {
          return
        }
        applyMatches(availableMatches)
        setServiceState('ready')
      } catch (error) {
        if (active) {
          setServiceState('error')
          setServiceError(errorMessage(error))
        }
      } finally {
        if (active) {
          setMatchesLoading(false)
        }
      }
    }
    void refresh()
    return () => {
      active = false
    }
  }, [applyMatches, loadMatches])

  useEffect(() => {
    const speechWindow = window as SpeechWindow
    setSpeechSupported(
      Boolean(speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition),
    )
  }, [])

  useEffect(() => {
    if (!activeMatch) {
      cursorRef.current = 0
      return
    }

    let active = true
    let retryTimer: number | undefined
    let stableTimer: number | undefined
    let retryCount = 0
    let socket: WebSocket | undefined
    let messageQueue = Promise.resolve()
    cursorRef.current = 0

    const appendBall = (ball: Ball) => {
      if (ball.seq <= cursorRef.current) {
        return
      }
      cursorRef.current = ball.seq
      setBalls((current) => [...current, ball].slice(-600))
      const line = ball.ai_commentary || ball.template_commentary
      if (line) {
        setCommentary((current) =>
          updateCommentary(
            current,
            ball.seq,
            { text: line, ai: Boolean(ball.ai_commentary) },
            cursorRef.current,
          ),
        )
      }
    }

    const appendChat = (chat: ChatMessage) => {
      setChats((current) => {
        const merged = new Map(current.map((message) => [message.seq, message]))
        merged.set(chat.seq, chat)
        return [...merged.values()].sort((left, right) => left.seq - right.seq).slice(-60)
      })
    }

    const handleEvent = async (raw: unknown) => {
      const event = parseLiveEvent(raw)
      if (!event) {
        setLiveError('The live feed sent an event this version cannot display.')
        return
      }
      setLiveError('')
      if (event.type === 'reset') {
        cursorRef.current = Math.max(0, (event.earliestSeq ?? 1) - 1)
        setBalls([])
        setCommentary({})
        return
      }
      if (event.type === 'ball') {
        if (event.seq > cursorRef.current + 1 && cursorRef.current > 0) {
          const missing = await apiRequest<BallListResponse>(
            `/api/matches/${encodeURIComponent(activeMatch.id)}/balls?since=${cursorRef.current}`,
          )
          missing.balls.forEach(appendBall)
        }
        appendBall(event)
        return
      }
      if (event.type === 'chat') {
        appendChat(event)
        return
      }
      setCommentary((current) =>
        updateCommentary(
          current,
          event.seq,
          { text: event.text, ai: true },
          cursorRef.current,
        ),
      )
    }

    const connect = () => {
      if (!active) {
        return
      }
      const endpoint = new URL('/ws', window.location.href)
      endpoint.protocol = endpoint.protocol === 'https:' ? 'wss:' : 'ws:'
      endpoint.searchParams.set('matchId', activeMatch.id)
      endpoint.searchParams.set('since', String(cursorRef.current))
      socket = new WebSocket(endpoint)
      setLiveState(retryCount > 0 ? 'reconnecting' : 'connecting')

      socket.onopen = () => {
        if (!active) {
          socket?.close()
          return
        }
        setLiveState('connected')
        setLiveError('')
        stableTimer = window.setTimeout(() => {
          retryCount = 0
        }, 30_000)
      }
      socket.onmessage = (message) => {
        messageQueue = messageQueue
          .then(async () => {
            if (!active || typeof message.data !== 'string') {
              return
            }
            let parsed: unknown
            try {
              parsed = JSON.parse(message.data) as unknown
            } catch {
              setLiveError('The live feed sent an unreadable event.')
              return
            }
            await handleEvent(parsed)
          })
          .catch((error: unknown) => {
            if (active) {
              setLiveError(errorMessage(error))
            }
          })
      }
      socket.onclose = () => {
        if (!active) {
          return
        }
        if (stableTimer !== undefined) {
          window.clearTimeout(stableTimer)
        }
        setLiveState('reconnecting')
        retryCount += 1
        const delay = Math.min(1000 * 2 ** Math.min(retryCount, 3), 8000)
        retryTimer = window.setTimeout(connect, delay)
      }
      socket.onerror = () => {
        socket?.close()
      }
    }

    connect()
    return () => {
      active = false
      if (retryTimer !== undefined) {
        window.clearTimeout(retryTimer)
      }
      if (stableTimer !== undefined) {
        window.clearTimeout(stableTimer)
      }
      socket?.close()
    }
  }, [activeMatch])

  const loadLeaderboard = useCallback(async () => {
    if (!activeMatch) {
      return []
    }
    const result = await apiRequest<LeaderboardResponse>(
      `/api/matches/${encodeURIComponent(activeMatch.id)}/leaderboard`,
    )
    return result.entries
  }, [activeMatch])

  const refreshLeaderboard = useCallback(async () => {
    try {
      setLeaderboard(await loadLeaderboard())
      setLeaderboardError('')
    } catch (error) {
      setLeaderboardError(errorMessage(error))
    }
  }, [loadLeaderboard])

  useEffect(() => {
    let active = true
    const refresh = () => {
      void loadLeaderboard()
        .then((entries) => {
          if (active) {
            setLeaderboard(entries)
            setLeaderboardError('')
          }
        })
        .catch((error: unknown) => {
          if (active) {
            setLeaderboardError(errorMessage(error))
          }
        })
    }
    refresh()
    const timer = window.setInterval(refresh, 15_000)
    return () => window.clearInterval(timer)
  }, [loadLeaderboard])

  const latestBall = balls[balls.length - 1]
  const currentLoop = latestBall?.loop_no ?? 0
  const currentInnings = latestBall?.innings ?? 1
  const inningsBalls = useMemo(
    () =>
      balls.filter(
        (ball) =>
          ball.loop_no === currentLoop && ball.innings === currentInnings,
      ),
    [balls, currentInnings, currentLoop],
  )
  const legalBalls = inningsBalls.filter(
    (ball) => !['wide', 'no_ball'].includes(ball.extra_type),
  )
  const runs = inningsBalls.reduce((total, ball) => total + ball.total_runs, 0)
  const wickets = inningsBalls.filter((ball) => ball.wicket).length
  const runRate = legalBalls.length ? (runs * 6) / legalBalls.length : 0
  const target =
    currentInnings === 2
      ? balls
          .filter((ball) => ball.loop_no === currentLoop && ball.innings === 1)
          .reduce((total, ball) => total + ball.total_runs, 0) + 1
      : null
  const nextOver = nextPredictionTarget(balls)
  const recentBalls = [...balls].slice(-12).reverse()
  const currentTeam = activeMatch
    ? currentInnings === 1
      ? activeMatch.home_team
      : activeMatch.away_team
    : ''

  const submitAuth = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setAuthBusy(true)
    setAuthError('')
    try {
      const endpoint =
        authMode === 'signup' ? '/api/auth/signup' : '/api/auth/login'
      const body =
        authMode === 'signup'
          ? { email: authEmail, password: authPassword, name: authName }
          : { email: authEmail, password: authPassword }
      const result = await apiRequest<AuthResponse>(endpoint, {
        method: 'POST',
        body: JSON.stringify(body),
      })
      setAuth({ token: result.token, user: result.user })
      setAuthPassword('')
      setAuthError('')
    } catch (error) {
      setAuthError(errorMessage(error))
    } finally {
      setAuthBusy(false)
    }
  }

  const submitChat = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!activeMatch || !auth || !chatText.trim()) {
      return
    }
    setChatBusy(true)
    setChatError('')
    try {
      const message = await apiRequest<ChatMessage>(
        `/api/matches/${encodeURIComponent(activeMatch.id)}/chat`,
        { method: 'POST', body: JSON.stringify({ text: chatText }) },
        auth.token,
      )
      setChats((current) => {
        const merged = new Map(current.map((item) => [item.seq, item]))
        merged.set(message.seq, message)
        return [...merged.values()].sort((left, right) => left.seq - right.seq).slice(-60)
      })
      setChatText('')
    } catch (error) {
      setChatError(errorMessage(error))
    } finally {
      setChatBusy(false)
    }
  }

  const submitAsk = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!activeMatch || !askQuestion.trim()) {
      return
    }
    setAskBusy(true)
    setAskError('')
    setAskAnswer('')
    try {
      const result = await apiRequest<{ answer: string }>(
        `/api/matches/${encodeURIComponent(activeMatch.id)}/ask`,
        { method: 'POST', body: JSON.stringify({ question: askQuestion }) },
      )
      setAskAnswer(result.answer)
    } catch (error) {
      setAskError(errorMessage(error))
    } finally {
      setAskBusy(false)
    }
  }

  const speakAskQuestion = () => {
    const speechWindow = window as SpeechWindow
    const SpeechRecognition =
      speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition
    if (!SpeechRecognition) {
      return
    }

    const recognition = new SpeechRecognition()
    recognition.lang = navigator.language
    recognition.continuous = false
    recognition.interimResults = false
    recognition.onresult = (event) => {
      const transcript = Array.from(event.results)
        .filter((result) => result.isFinal)
        .map((result) => result[0]?.transcript ?? '')
        .join(' ')
        .trim()
        .slice(0, 400)
      if (transcript) {
        setAskQuestion(transcript)
      }
    }
    recognition.onerror = (event) => {
      if (
        event.error === 'not-allowed' ||
        event.error === 'service-not-allowed'
      ) {
        setSpeechError('Microphone permission denied.')
      }
    }
    recognition.onend = () => setSpeechListening(false)

    setSpeechError('')
    setSpeechListening(true)
    recognition.start()
  }

  const submitPrediction = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!activeMatch || !auth || auth.user.role !== 'fan') {
      return
    }
    setPredictionBusy(true)
    setPredictionError('')
    setPredictionMessage('')
    try {
      await apiRequest(
        `/api/matches/${encodeURIComponent(activeMatch.id)}/predictions`,
        {
          method: 'POST',
          body: JSON.stringify({
            innings: nextOver.innings,
            over: nextOver.over,
            bucket: predictionBucket,
          }),
        },
        auth.token,
      )
      setPredictionMessage(
        `Locked in for innings ${nextOver.innings}, over ${nextOver.over}.`,
      )
    } catch (error) {
      setPredictionError(errorMessage(error))
    } finally {
      setPredictionBusy(false)
    }
  }

  const simulateDueBalls = async () => {
    if (!activeMatch || !auth) {
      return
    }
    setSimulateMessage('')
    try {
      const result = await apiRequest<BallListResponse>(
        `/api/matches/${encodeURIComponent(activeMatch.id)}/simulate`,
        { method: 'POST' },
        auth.token,
      )
      if (result.balls.length) {
        setBalls((current) => {
          const merged = new Map(current.map((ball) => [ball.seq, ball]))
          result.balls.forEach((ball) => merged.set(ball.seq, ball))
          return [...merged.values()].sort((left, right) => left.seq - right.seq).slice(-600)
        })
        cursorRef.current = Math.max(
          cursorRef.current,
          ...result.balls.map((ball) => ball.seq),
        )
        setSimulateMessage(`${result.balls.length} due delivery added to the feed.`)
      } else {
        setSimulateMessage('No clock-due deliveries right now.')
      }
    } catch (error) {
      setSimulateMessage(errorMessage(error))
    }
  }

  const statusMessage = {
    checking: 'Checking service',
    ready: 'Service ready',
    error: 'Service unavailable',
  }[serviceState]

  const retryLoadingMatches = async () => {
    setMatchesLoading(true)
    setServiceState('checking')
    setServiceError('')
    try {
      applyMatches(await loadMatches())
      setServiceState('ready')
    } catch (error) {
      setServiceState('error')
      setServiceError(errorMessage(error))
    } finally {
      setMatchesLoading(false)
    }
  }
  const liveMessage = {
    connecting: 'Connecting to live feed…',
    connected: 'Live feed connected',
    reconnecting: 'Reconnecting to live feed…',
  }[liveState]

  return (
    <main className="page-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Krikbuzz Live home">
          <span className="brand-mark" aria-hidden="true">K</span>
          <span>Krikbuzz <strong>Live</strong></span>
        </a>
        <div className="header-status">
          <span
            className={`service-status service-status--${serviceState}`}
            role="status"
            aria-live="polite"
          >
            <span className="status-dot" aria-hidden="true" />
            {statusMessage}
          </span>
          <span
            className={`live-status live-status--${liveState}`}
            role="status"
            aria-live="polite"
          >
            <span className="status-dot" aria-hidden="true" />
            {liveMessage}
          </span>
        </div>
      </header>

      <section className="welcome" aria-labelledby="welcome-title">
        <div>
          <p className="eyebrow">EVERY BALL. EVERY MOMENT.</p>
          <h1 id="welcome-title">Cricket, as it happens.</h1>
          <p className="intro">
            Follow the action live, make your call, and see how you stack up.
          </p>
        </div>
        {matches.length > 1 && (
          <label className="match-picker">
            <span>Match</span>
            <select
              value={selectedMatchId ?? ''}
              onChange={(event) => {
                setSelectedMatchId(event.target.value)
                setBalls([])
                setChats([])
                setCommentary({})
                cursorRef.current = 0
                setLiveError('')
                setLiveState('connecting')
              }}
            >
              {matches.map((match) => (
                <option key={match.id} value={match.id}>{match.title}</option>
              ))}
            </select>
          </label>
        )}
      </section>

      {serviceState === 'error' && (
        <div className="notice notice--error" role="alert">
          <span>{serviceError}</span>
          <button className="button button--quiet" onClick={retryLoadingMatches}>
            Try again
          </button>
        </div>
      )}

      {matchesLoading ? (
        <section className="panel loading-panel" aria-live="polite">
          <span className="loading-mark" aria-hidden="true" />
          <p>Finding the live match…</p>
        </section>
      ) : matches.length === 0 ? (
        <section className="panel empty-panel">
          <p className="eyebrow">MATCH CENTRE</p>
          <h2>No matches yet</h2>
          <p className="muted">The match list is empty. Try again in a moment.</p>
          <button className="button button--quiet" onClick={retryLoadingMatches}>
            Refresh matches
          </button>
        </section>
      ) : activeMatch ? (
        <>
          <section className="scoreboard panel" aria-labelledby="score-title">
            <div className="scoreboard-top">
              <div>
                <p className="eyebrow">ON THE FIELD · {activeMatch.status.toUpperCase()}</p>
                <h2 id="score-title">{activeMatch.title}</h2>
              </div>
              {auth?.user.role === 'admin' && (
                <button className="button button--quiet" onClick={() => void simulateDueBalls()}>
                  Advance due balls
                </button>
              )}
            </div>
            <div className="scoreboard-main">
              <div>
                <p className="team-label">{currentTeam || activeMatch.home_team}</p>
                <p className="score-value">
                  {runs}<span>/</span>{wickets}
                </p>
                <p className="score-details">
                  {formatOvers(legalBalls.length)} overs
                  <span aria-hidden="true"> · </span>
                  RR {runRate.toFixed(2)}
                  {target !== null && <span> · Target {target}</span>}
                </p>
              </div>
              <div className="teams">
                <div className={currentInnings === 1 ? 'team team--batting' : 'team'}>
                  <span className="team-initial" aria-hidden="true">
                    {activeMatch.home_team.slice(0, 1)}
                  </span>
                  <span>{activeMatch.home_team}</span>
                  {currentInnings === 1 && <span className="batting-tag">BATTING</span>}
                </div>
                <div className={currentInnings === 2 ? 'team team--batting' : 'team'}>
                  <span className="team-initial team-initial--alt" aria-hidden="true">
                    {activeMatch.away_team.slice(0, 1)}
                  </span>
                  <span>{activeMatch.away_team}</span>
                  {currentInnings === 2 && <span className="batting-tag">BATTING</span>}
                </div>
              </div>
            </div>
            {simulateMessage && (
              <p className="form-message" role="status">{simulateMessage}</p>
            )}
            {liveError && <p className="inline-error" role="alert">{liveError}</p>}
          </section>

          <div className="content-grid">
            <div className="main-column">
              <section className="panel section-panel" aria-labelledby="deliveries-title">
                <div className="section-heading">
                  <div>
                    <p className="eyebrow">BALL BY BALL</p>
                    <h2 id="deliveries-title">The action</h2>
                  </div>
                  <span className={`live-chip live-chip--${liveState}`}>
                    <span className="status-dot" aria-hidden="true" />
                    {liveState === 'connected' ? 'LIVE' : liveState.toUpperCase()}
                  </span>
                </div>
                {recentBalls.length === 0 ? (
                  <p className="empty-state" role="status">
                    {liveState === 'connected'
                      ? 'Waiting for the first delivery…'
                      : 'Connecting to the match feed. Deliveries will appear here.'}
                  </p>
                ) : (
                  <ol className="delivery-list" aria-live="polite" aria-relevant="additions">
                    {recentBalls.map((ball) => {
                      const line =
                        commentary[ball.seq]?.text ??
                        ball.ai_commentary ??
                        ball.template_commentary
                      const isAi =
                        commentary[ball.seq]?.ai ?? Boolean(ball.ai_commentary)
                      return (
                        <li className="delivery-item" key={ball.seq}>
                          <span className="delivery-marker">
                            {ball.wicket ? 'W' : ball.total_runs}
                          </span>
                          <div className="delivery-copy">
                            <div className="delivery-meta">
                              <span>#{ball.seq}</span>
                              <span>Innings {ball.innings} · {ball.over - 1}.{ball.legal_ball_number}</span>
                              {isAi && <span className="ai-tag">AI CALL</span>}
                            </div>
                            <p>
                              {line ?? `${ball.batter} faced ${ball.bowler}.`}
                            </p>
                          </div>
                        </li>
                      )
                    })}
                  </ol>
                )}
              </section>

              <section className="panel section-panel ask-panel" aria-labelledby="ask-title">
                <div>
                  <p className="eyebrow">ASK THE MATCH</p>
                  <h2 id="ask-title">Need a quick read?</h2>
                  <p className="muted">
                    Ask about the score, current over, last ball, or leaderboard.
                  </p>
                </div>
                <form className="ask-form" onSubmit={(event) => void submitAsk(event)}>
                  <label className="visually-hidden" htmlFor="ask-question">
                    Ask about the match
                  </label>
                  <input
                    id="ask-question"
                    maxLength={400}
                    placeholder="What is the score?"
                    value={askQuestion}
                    onChange={(event) => setAskQuestion(event.target.value)}
                  />
                  {speechSupported && (
                    <button
                      aria-label="Speak your question"
                      className="button button--quiet"
                      disabled={speechListening || askBusy}
                      onClick={speakAskQuestion}
                      type="button"
                    >
                      {speechListening ? 'Listening…' : 'Mic'}
                    </button>
                  )}
                  <button className="button button--primary" disabled={askBusy}>
                    {askBusy ? 'Thinking…' : 'Ask'}
                  </button>
                </form>
                {speechError && <p className="inline-error" role="alert">{speechError}</p>}
                {askError && <p className="inline-error" role="alert">{askError}</p>}
                {askAnswer && <p className="answer" role="status">{askAnswer}</p>}
              </section>
            </div>

            <aside className="side-column" aria-label="Fan features">
              <section className="panel section-panel account-panel" aria-labelledby="account-title">
                {auth ? (
                  <>
                    <div className="section-heading">
                      <div>
                        <p className="eyebrow">YOUR ACCOUNT</p>
                        <h2 id="account-title">Welcome, {auth.user.name}</h2>
                      </div>
                      <span className="role-chip">{auth.user.role}</span>
                    </div>
                    <p className="muted account-email">{auth.user.email}</p>
                    <button
                      className="button button--quiet"
                      onClick={() => {
                        setAuth(null)
                        setAuthError('')
                      }}
                    >
                      Sign out
                    </button>
                  </>
                ) : (
                  <>
                    <p className="eyebrow">JOIN THE CROWD</p>
                    <h2 id="account-title">
                      {authMode === 'login' ? 'Welcome back' : 'Create your fan account'}
                    </h2>
                    <div className="auth-tabs" role="tablist" aria-label="Account access">
                      <button
                        id="login-tab"
                        className={authMode === 'login' ? 'auth-tab auth-tab--active' : 'auth-tab'}
                        role="tab"
                        aria-selected={authMode === 'login'}
                        aria-controls="auth-panel"
                        onClick={() => {
                          setAuthMode('login')
                          setAuthError('')
                        }}
                      >
                        Sign in
                      </button>
                      <button
                        id="signup-tab"
                        className={authMode === 'signup' ? 'auth-tab auth-tab--active' : 'auth-tab'}
                        role="tab"
                        aria-selected={authMode === 'signup'}
                        aria-controls="auth-panel"
                        onClick={() => {
                          setAuthMode('signup')
                          setAuthError('')
                        }}
                      >
                        Sign up
                      </button>
                    </div>
                    <form
                      id="auth-panel"
                      className="stack-form"
                      onSubmit={(event) => void submitAuth(event)}
                      aria-labelledby={authMode === 'login' ? 'login-tab' : 'signup-tab'}
                    >
                      {authMode === 'signup' && (
                        <label>
                          Name
                          <input
                            autoComplete="name"
                            maxLength={80}
                            required
                            value={authName}
                            onChange={(event) => setAuthName(event.target.value)}
                          />
                        </label>
                      )}
                      <label>
                        Email
                        <input
                          autoComplete="email"
                          required
                          type="email"
                          value={authEmail}
                          onChange={(event) => setAuthEmail(event.target.value)}
                        />
                      </label>
                      <label>
                        Password
                        <input
                          autoComplete={authMode === 'login' ? 'current-password' : 'new-password'}
                          minLength={authMode === 'signup' ? 8 : undefined}
                          required
                          type="password"
                          value={authPassword}
                          onChange={(event) => setAuthPassword(event.target.value)}
                        />
                      </label>
                      {authError && <p className="inline-error" role="alert">{authError}</p>}
                      <button className="button button--primary button--wide" disabled={authBusy}>
                        {authBusy
                          ? 'Please wait…'
                          : authMode === 'login'
                            ? 'Sign in'
                            : 'Create fan account'}
                      </button>
                    </form>
                  </>
                )}
              </section>

              <section className="panel section-panel prediction-panel" aria-labelledby="prediction-title">
                <p className="eyebrow">MAKE YOUR CALL</p>
                <h2 id="prediction-title">Next over runs</h2>
                <p className="muted">
                  Innings {nextOver.innings} · Over {nextOver.over}
                </p>
                <form
                  className="prediction-form"
                  onSubmit={(event) => void submitPrediction(event)}
                >
                  <fieldset disabled={!auth || auth.user.role !== 'fan' || predictionBusy}>
                    <legend className="visually-hidden">Predicted runs this over</legend>
                    <div className="bucket-options">
                      {(['0-5', '6-10', '11+'] as const).map((bucket) => (
                        <label
                          className={
                            predictionBucket === bucket
                              ? 'bucket-option bucket-option--selected'
                              : 'bucket-option'
                          }
                          key={bucket}
                        >
                          <input
                            checked={predictionBucket === bucket}
                            name="prediction"
                            onChange={() => setPredictionBucket(bucket)}
                            type="radio"
                            value={bucket}
                          />
                          <span>{bucket}</span>
                        </label>
                      ))}
                    </div>
                  </fieldset>
                  <button
                    className="button button--primary button--wide"
                    disabled={!auth || auth.user.role !== 'fan' || predictionBusy}
                  >
                    {predictionBusy ? 'Locking…' : 'Lock prediction'}
                  </button>
                  {!auth && <p className="form-hint">Sign in to make a prediction.</p>}
                  {auth?.user.role === 'admin' && (
                    <p className="form-hint">Fan accounts can make predictions.</p>
                  )}
                  {predictionMessage && (
                    <p className="form-message" role="status">{predictionMessage}</p>
                  )}
                  {predictionError && (
                    <p className="inline-error" role="alert">{predictionError}</p>
                  )}
                </form>
              </section>

              <section className="panel section-panel chat-panel" aria-labelledby="chat-title">
                <div className="section-heading">
                  <div>
                    <p className="eyebrow">FAN CHAT</p>
                    <h2 id="chat-title">The stands</h2>
                  </div>
                  <span className="chat-count">{chats.length}</span>
                </div>
                <div className="chat-messages" aria-live="polite" aria-relevant="additions">
                  {chats.length === 0 ? (
                    <p className="empty-state">No messages yet. Start the conversation.</p>
                  ) : (
                    <ul>
                      {chats.slice(-12).map((message) => (
                        <li key={message.seq}>
                          <span className="chat-name">{message.name}</span>
                          <p>{message.text}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                {auth ? (
                  <form className="chat-form" onSubmit={(event) => void submitChat(event)}>
                    <label className="visually-hidden" htmlFor="chat-message">
                      Write a chat message
                    </label>
                    <input
                      id="chat-message"
                      maxLength={500}
                      placeholder="Keep it friendly…"
                      value={chatText}
                      onChange={(event) => setChatText(event.target.value)}
                    />
                    <button
                      className="button button--primary"
                      disabled={chatBusy || !chatText.trim()}
                    >
                      {chatBusy ? 'Sending…' : 'Send'}
                    </button>
                  </form>
                ) : (
                  <p className="form-hint">Sign in to join the chat.</p>
                )}
                {chatError && <p className="inline-error" role="alert">{chatError}</p>}
              </section>

              <section className="panel section-panel leaderboard-panel" aria-labelledby="leaderboard-title">
                <div className="section-heading">
                  <div>
                    <p className="eyebrow">PREDICTION POINTS</p>
                    <h2 id="leaderboard-title">Leaderboard</h2>
                  </div>
                  <button
                    aria-label="Refresh leaderboard"
                    className="refresh-button"
                    onClick={() => void refreshLeaderboard()}
                  >
                    ↻
                  </button>
                </div>
                {leaderboardError ? (
                  <p className="inline-error" role="alert">{leaderboardError}</p>
                ) : leaderboard.length === 0 ? (
                  <p className="empty-state">Points appear after an over is completed.</p>
                ) : (
                  <ol className="leaderboard-list">
                    {leaderboard.slice(0, 5).map((entry) => (
                      <li key={entry.user_id}>
                        <span className="leaderboard-rank">{entry.rank}</span>
                        <span className="leaderboard-name">{entry.name}</span>
                        <strong>{entry.points}</strong>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            </aside>
          </div>
        </>
      ) : null}

      <footer className="footer">
        <span>Krikbuzz Live</span>
        <span>Live score · Fan predictions · Match chat</span>
      </footer>
    </main>
  )
}

export default App
