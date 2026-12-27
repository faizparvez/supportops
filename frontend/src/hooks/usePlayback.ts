import { useCallback, useEffect, useState } from 'react'

/** True when the visitor asked their system for less motion. jsdom has no matchMedia. */
export function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

/**
 * A looping slideshow clock for the landing page animations. `delays[i]` is how long frame i
 * stays, in ms; after the last frame it starts over. With reduced motion it starts paused on the
 * last frame (the finished picture), so nothing moves until the visitor presses Play.
 */
export function usePlayback(delays: readonly number[]) {
  const last = delays.length - 1
  const [reduced] = useState(prefersReducedMotion)
  const [frame, setFrame] = useState(reduced ? last : 0)
  const [playing, setPlaying] = useState(!reduced)

  useEffect(() => {
    if (!playing) return
    const timer = setTimeout(() => setFrame((f) => (f >= last ? 0 : f + 1)), delays[frame])
    return () => clearTimeout(timer)
  }, [playing, frame, delays, last])

  const toggle = useCallback(() => {
    if (!playing && frame === last) setFrame(0)
    setPlaying(!playing)
  }, [playing, frame, last])

  return { frame, playing, toggle }
}
