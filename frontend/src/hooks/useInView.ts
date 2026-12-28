import { useEffect, useRef, useState } from 'react'

/** True when scroll animations should be skipped: reduced motion, or no way to detect scrolling. */
export function motionIsOff() {
  return (
    typeof IntersectionObserver === 'undefined' ||
    (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  )
}

/**
 * Tells you once, and only once, that an element has scrolled into view. Shared by Reveal, the
 * flow diagram and the problem panel so the scroll detection and the "motion is off" rule live in
 * one place. With motion off it starts as true, so the page renders finished with no animation.
 */
export function useInView<T extends Element>(threshold = 0.15) {
  const ref = useRef<T>(null)
  const [inView, setInView] = useState(motionIsOff)

  useEffect(() => {
    const el = ref.current
    if (inView || !el) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return
        setInView(true)
        observer.disconnect()
      },
      { threshold },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [inView, threshold])

  return { ref, inView }
}
