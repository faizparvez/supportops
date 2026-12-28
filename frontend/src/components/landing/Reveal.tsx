import type { ElementType, ReactNode } from 'react'

import { useInView } from '@/hooks/useInView'

interface Props {
  children: ReactNode
  /** Extra wait in ms, so neighbours appear one after another. */
  delay?: number
  as?: ElementType
  className?: string
}

/**
 * Fades its content in and lifts it 16px the first time it scrolls into view. Only opacity and
 * transform change, so the layout never shifts. With motion off it is plain markup.
 */
export function Reveal({ children, delay = 0, as: Tag = 'div', className = '' }: Props) {
  const { ref, inView } = useInView<HTMLElement>()
  return (
    <Tag
      ref={ref}
      style={{ transitionDelay: inView ? `${delay}ms` : undefined }}
      className={`transition-[opacity,transform] duration-500 ease-out motion-reduce:transition-none ${
        inView ? 'translate-y-0 opacity-100' : 'translate-y-4 opacity-0'
      } ${className}`}
    >
      {children}
    </Tag>
  )
}
