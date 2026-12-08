import { useLayoutEffect, useRef } from 'react'

export default function HeaderCompass() {
  const suspension = useRef<HTMLSpanElement>(null)
  const motion = useRef<Animation>()

  useLayoutEffect(() => {
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)')
    const settle = () => motion.current?.cancel()
    if (!reducedMotion.matches) {
      motion.current = suspension.current?.animate([
        { transform: 'rotate(-8deg)' }, { transform: 'rotate(5deg)', offset: .42 },
        { transform: 'rotate(-2deg)', offset: .77 }, { transform: 'rotate(0deg)' },
      ], { duration: 780, easing: 'ease-in-out' })
    }
    reducedMotion.addEventListener('change', settle)
    return () => { reducedMotion.removeEventListener('change', settle); settle() }
  }, [])

  function swing() {
    const compass = suspension.current
    if (!compass) return
    const angle = getComputedStyle(compass).transform
    motion.current?.cancel()
    motion.current = matchMedia('(prefers-reduced-motion: reduce)').matches
      ? compass.animate([{ opacity: 1 }, { opacity: .7 }, { opacity: 1 }], { duration: 220 })
      : compass.animate([
        { transform: angle, easing: 'ease-out' },
        { transform: 'rotate(-23deg)', offset: .18, easing: 'ease-in-out' },
        { transform: 'rotate(15deg)', offset: .46, easing: 'ease-in-out' },
        { transform: 'rotate(-8deg)', offset: .69, easing: 'ease-in-out' },
        { transform: 'rotate(3deg)', offset: .87, easing: 'ease-out' },
        { transform: 'rotate(0deg)' },
      ], { duration: 1120 })
  }

  return <button className="header-compass" type="button" aria-label="Swing compass" title="Swing compass" onClick={swing}>
    <span ref={suspension} className="compass-suspension" aria-hidden="true">
      <span className="compass-chain"><i /><i /><i /></span>
      <span className="compass-bezel">
        <span className="compass-dial">
          <span className="compass-north">N</span>
          <span className="compass-needle" />
        </span>
      </span>
    </span>
  </button>
}
