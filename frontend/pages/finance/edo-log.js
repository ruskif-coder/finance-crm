// Отдельный лог Диадока (08.12.2026): сообщения, события синхронизации и заявки.
// Открывается кнопкой «Лог Диадок» из шапки мастер-сделок; данные — `/master-deals/edo-log`.
import Head from 'next/head'
import Navbar from '@/components/Navbar'
import ExchangeLogs from '@/components/traffic/ExchangeLogs'
import { UI } from '@/components/salesTableKit'

export default function EdoLogPage() {
  return (
    <div className="navy-scr" style={{ minHeight: '100vh', background: 'var(--page-bg) fixed', fontFamily: UI, color: 'var(--text-primary)' }}>
      <Head><title>Лог Диадок · Мастер-сделки | SIMB-AD ERP</title></Head>
      <Navbar active="master_deals" />
      <div style={{ maxWidth: 1600, margin: '0 auto', padding: '22px 28px 40px' }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, marginBottom: 14 }}>
          <h1 style={{ margin: 0, fontSize: 24, fontWeight: 800, letterSpacing: '-0.025em' }}>Лог Диадок</h1>
          <span style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>сообщения, события синхронизации и заявки на подпись</span>
        </div>
        <ExchangeLogs initial="edo" only="edo" apiBase="/master-deals/edo-log" canDownload={false} />
      </div>
    </div>
  )
}
