import { ArrowDown, ArrowRight } from 'lucide-react'

import { useInView } from '@/hooks/useInView'

const box = 'fill-card stroke-deep/35'
const line = 'fill-none stroke-deep/50'

/**
 * The conversation graph in one picture (backend/src/supportops/graph/builder.py). Wide screens
 * get the SVG. Phones get the same routes as a vertical flow of boxes and arrows, which is also
 * the version screen readers read (the SVG is decoration).
 */
export function FlowDiagram() {
  const { ref, inView } = useInView<HTMLDivElement>(0.3)
  // Each connector is drawn by animating its dash offset from fully hidden to fully shown.
  // pathLength={1} makes the dash maths the same for every path, whatever its real length.
  const draw = {
    className: `${line} transition-[stroke-dashoffset] duration-1000 ease-out motion-reduce:transition-none`,
    pathLength: 1,
    strokeDasharray: 1,
    strokeDashoffset: inView ? 0 : 1,
  }
  return (
    <div ref={ref}>
        <svg
          viewBox="0 0 960 384"
          aria-hidden="true"
          className="hidden h-auto w-full lg:block"
          fontFamily="inherit"
        >
          <defs>
            <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
              <path
                d="M0 0 L8 4 L0 8 z"
                className={`fill-muted-foreground/70 transition-opacity delay-[800ms] duration-300 motion-reduce:transition-none ${inView ? 'opacity-100' : 'opacity-0'}`}
              />
            </marker>
          </defs>

          {/* connectors: every lane's centre is at y = 52, 148, 244 or 340 */}
          <path d="M150 244 H190" {...draw} markerEnd="url(#arrow)" />
          <path d="M320 244 C350 244 350 52 380 52" {...draw} markerEnd="url(#arrow)" />
          <path d="M320 244 C350 244 350 148 380 148" {...draw} markerEnd="url(#arrow)" />
          <path d="M320 244 H380" {...draw} markerEnd="url(#arrow)" />
          <path d="M320 244 C350 244 350 340 380 340" {...draw} markerEnd="url(#arrow)" />
          <path d="M550 244 H570" {...draw} markerEnd="url(#arrow)" />
          <path d="M600 52 C710 52 740 244 815 244" {...draw} markerEnd="url(#arrow)" />
          <path d="M600 148 C700 148 740 244 815 244" {...draw} markerEnd="url(#arrow)" />
          <path d="M740 244 H815" {...draw} markerEnd="url(#arrow)" />
          <path d="M600 340 C710 340 740 244 815 244" {...draw} markerEnd="url(#arrow)" />

          <Node x={10} y={216} w={140} title="Message" sub="from the customer" />
          <Node x={190} y={216} w={130} title="Intent" sub="classify_intent" strong />
          <Node x={380} y={24} w={220} title="Documents" sub="rag_answer: search, cite" />
          <Node x={380} y={120} w={220} title="Order tools" sub="lookup_order, list_orders" />
          <Node x={380} y={216} w={170} title="Policy check" sub="refund_policy: 5 rules" />
          <Node x={570} y={216} w={170} title="Human approval" sub="approval_gate: pauses" accent />
          <Node x={380} y={312} w={220} title="Human handover" sub="escalate: files a ticket" />
          <Node x={815} y={216} w={140} title="Reply" sub="saved, then sent" />

          <Label x={382} y={16} text="question" />
          <Label x={382} y={112} text="order" />
          <Label x={382} y={208} text="refund" />
          <Label x={382} y={304} text="complaint or human" />
        </svg>

        <div className="mt-8 flex flex-col items-stretch gap-2 lg:sr-only">
          <FlowBox title="Message" sub="from the customer" />
          <Down />
          <FlowBox title="Intent" sub="classify_intent" strong />
          <Down />
          <Route label="question">
            <FlowBox title="Documents" sub="rag_answer: search, cite" />
          </Route>
          <Route label="order">
            <FlowBox title="Order tools" sub="lookup_order, list_orders" />
          </Route>
          <Route label="refund">
            <FlowBox title="Policy check" sub="refund_policy: 5 rules" />
            <ArrowRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
            <FlowBox title="Human approval" sub="approval_gate: pauses" accent />
          </Route>
          <Route label="complaint or human">
            <FlowBox title="Human handover" sub="escalate: files a ticket" />
          </Route>
          <Down />
          <FlowBox title="Reply" sub="saved, then sent" />
        </div>

      <p className="mt-6 max-w-2xl text-sm text-muted-foreground">
        The intent step is a model call, so it can be wrong. That is why the rules that matter, the
        refund policy and the approval, do not depend on it.
      </p>
    </div>
  )
}

function Down() {
  return <ArrowDown aria-hidden="true" className="size-4 self-center text-muted-foreground" />
}

function Route({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="ml-3 border-l-2 border-border pl-4">
      <p className="mb-1.5 text-xs tracking-wide text-muted-foreground uppercase">{label}</p>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  )
}

function FlowBox({
  title,
  sub,
  strong,
  accent,
}: {
  title: string
  sub: string
  strong?: boolean
  accent?: boolean
}) {
  return (
    <div
      className={
        'rounded-lg border px-3.5 py-2.5 ' +
        (accent ? 'border-primary bg-primary-soft ' : 'border-deep/35 bg-card ') +
        (strong ? 'border-2' : '')
      }
    >
      <p className="text-sm font-semibold">{title}</p>
      <p className="font-mono text-xs text-muted-foreground">{sub}</p>
    </div>
  )
}

function Node({
  x,
  y,
  w,
  title,
  sub,
  strong,
  accent,
}: {
  x: number
  y: number
  w: number
  title: string
  sub: string
  strong?: boolean
  accent?: boolean
}) {
  return (
    <g>
      <rect
        x={x}
        y={y}
        width={w}
        height={56}
        rx={10}
        className={accent ? 'fill-primary-soft stroke-primary' : box}
        strokeWidth={strong || accent ? 2 : 1.25}
      />
      <text x={x + 14} y={y + 24} className="fill-foreground text-[14px] font-semibold">
        {title}
      </text>
      <text x={x + 14} y={y + 42} className="fill-muted-foreground font-mono text-[10.5px]">
        {sub}
      </text>
    </g>
  )
}

function Label({ x, y, text }: { x: number; y: number; text: string }) {
  return (
    <text x={x} y={y} className="fill-muted-foreground text-[11px] tracking-wide uppercase">
      {text}
    </text>
  )
}
