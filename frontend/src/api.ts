export interface Match {
  id: string
  title: string
  home_team: string
  away_team: string
  status: string
}

export interface User {
  id: string
  email: string
  name: string
  role: 'fan' | 'admin'
}

export interface AuthResponse {
  token: string
  user: User
}

export interface Ball {
  type: 'ball'
  seq: number
  loop_no: number
  innings: number
  over: number
  legal_ball_number: number
  batter: string
  bowler: string
  bat_runs: number
  extra_runs: number
  extra_type: string
  runs_completed: number
  wicket: boolean
  total_runs: number
  template_commentary: string | null
  ai_commentary: string | null
  created_at: string | null
}

export interface ChatMessage {
  type: 'chat'
  seq: number
  user_id: string
  name: string
  text: string
}

export interface CommentaryEvent {
  type: 'commentary'
  seq: number
  commentarySeq: number
  text: string
}

export interface ResetEvent {
  type: 'reset'
  earliestSeq: number | null
}

export interface BallListResponse {
  balls: Ball[]
}

export interface LeaderboardResponse {
  entries: Array<{
    rank: number
    user_id: string
    name: string
    points: number
  }>
}

export type LiveEvent = Ball | ChatMessage | CommentaryEvent | ResetEvent

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string,
): Promise<T> {
  const headers = new Headers(options.headers)
  headers.set('Accept', 'application/json')
  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetch(path, { ...options, headers })
  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text) as unknown
    } catch {
      payload = text
    }
  }

  if (!response.ok) {
    const detail =
      typeof payload === 'object' && payload !== null && 'detail' in payload
        ? payload.detail
        : payload
    const message =
      typeof detail === 'string'
        ? detail
        : detail
          ? JSON.stringify(detail)
          : `Request failed (${response.status}).`
    throw new Error(message)
  }

  return payload as T
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

export function parseLiveEvent(value: unknown): LiveEvent | null {
  if (!isRecord(value) || typeof value.type !== 'string') {
    return null
  }

  if (
    value.type === 'ball' &&
    isInteger(value.seq) &&
    isInteger(value.loop_no) &&
    isInteger(value.innings) &&
    isInteger(value.over) &&
    isInteger(value.legal_ball_number) &&
    typeof value.batter === 'string' &&
    typeof value.bowler === 'string' &&
    isInteger(value.bat_runs) &&
    isInteger(value.extra_runs) &&
    typeof value.extra_type === 'string' &&
    isInteger(value.runs_completed) &&
    typeof value.wicket === 'boolean' &&
    isInteger(value.total_runs) &&
    (value.template_commentary === null ||
      typeof value.template_commentary === 'string') &&
    (value.ai_commentary === null || typeof value.ai_commentary === 'string') &&
    (value.created_at === null || typeof value.created_at === 'string')
  ) {
    return {
      type: 'ball',
      seq: value.seq,
      loop_no: value.loop_no,
      innings: value.innings,
      over: value.over,
      legal_ball_number: value.legal_ball_number,
      batter: value.batter,
      bowler: value.bowler,
      bat_runs: value.bat_runs,
      extra_runs: value.extra_runs,
      extra_type: value.extra_type,
      runs_completed: value.runs_completed,
      wicket: value.wicket,
      total_runs: value.total_runs,
      template_commentary: value.template_commentary,
      ai_commentary: value.ai_commentary,
      created_at: value.created_at,
    }
  }

  if (
    value.type === 'chat' &&
    isInteger(value.seq) &&
    typeof value.user_id === 'string' &&
    typeof value.name === 'string' &&
    typeof value.text === 'string'
  ) {
    return {
      type: 'chat',
      seq: value.seq,
      user_id: value.user_id,
      name: value.name,
      text: value.text,
    }
  }

  if (
    value.type === 'commentary' &&
    isInteger(value.seq) &&
    isInteger(value.commentarySeq) &&
    typeof value.text === 'string'
  ) {
    return {
      type: 'commentary',
      seq: value.seq,
      commentarySeq: value.commentarySeq,
      text: value.text,
    }
  }

  if (
    value.type === 'reset' &&
    (value.earliestSeq === null || isInteger(value.earliestSeq))
  ) {
    return { type: 'reset', earliestSeq: value.earliestSeq }
  }

  return null
}
