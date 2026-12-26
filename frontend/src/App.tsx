import { useEffect, useState } from 'react'
import './App.css'

type Health = { status: 'ok' }
type ConnectionState = 'checking' | 'online' | 'offline'

function isHealth(value: unknown): value is Health {
  return (
    typeof value === 'object' &&
    value !== null &&
    'status' in value &&
    value.status === 'ok'
  )
}

function App() {
  const [connection, setConnection] = useState<ConnectionState>('checking')

  useEffect(() => {
    const controller = new AbortController()

    async function checkHealth() {
      try {
        const response = await fetch('/api/health', {
          headers: { Accept: 'application/json' },
          signal: controller.signal,
        })

        if (!response.ok || !isHealth(await response.json())) {
          throw new Error('The API returned an unexpected health response.')
        }

        setConnection('online')
      } catch {
        if (!controller.signal.aborted) {
          setConnection('offline')
        }
      }
    }

    void checkHealth()
    return () => controller.abort()
  }, [])

  const statusMessage = {
    checking: 'Checking the live service…',
    online: 'Live service is ready',
    offline: 'Could not reach the live service',
  }[connection]

  return (
    <main className="page-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Krikbuzz Live home">
          <span className="brand-mark" aria-hidden="true">K</span>
          <span>Krikbuzz <strong>Live</strong></span>
        </a>
        <span className="edition">MATCH CENTRE</span>
      </header>

      <section className="welcome" aria-labelledby="welcome-title">
        <p className="eyebrow">EVERY BALL. EVERY MOMENT.</p>
        <h1 id="welcome-title">Cricket, as it happens.</h1>
        <p className="intro">
          Follow the action live, make your call, and see how you stack up.
        </p>

        <div
          className={`service-status service-status--${connection}`}
          role="status"
          aria-live="polite"
        >
          <span className="status-dot" aria-hidden="true" />
          <span>{statusMessage}</span>
        </div>
      </section>

      <section className="match-placeholder" aria-labelledby="match-title">
        <div className="section-heading">
          <div>
            <p className="eyebrow">ON THE FIELD</p>
            <h2 id="match-title">Match centre</h2>
          </div>
          <span className="coming-soon">GETTING READY</span>
        </div>
        <p className="empty-state">
          The live match will appear here. Check back in a moment.
        </p>
      </section>
    </main>
  )
}

export default App
