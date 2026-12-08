import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Boxes, Braces, FlaskConical, GitFork, Layers3, Signpost } from 'lucide-react'

const landmarks = [
  { name: 'Modules', icon: Boxes, color: 'green',
    description: 'Modules group related code so it can be reused and maintained in one place.',
    example: 'A payments module might contain currency conversion and invoice helpers.' },
  { name: 'Functions', icon: Braces, color: 'green',
    description: 'Functions package a task into a named operation that other code can call.',
    example: 'A function can validate an email address or calculate a subtotal.' },
  { name: 'Classes', icon: Layers3, color: 'yellow',
    description: 'Classes define the data and behavior that a kind of object shares.',
    example: 'An Order class can hold line items and calculate the order total.' },
  { name: 'API routes', icon: Signpost, color: 'yellow',
    description: 'API routes connect an incoming request to the code that handles it.',
    example: 'A route such as GET /orders can call a function that fetches orders.' },
  { name: 'Tests', icon: FlaskConical, color: 'blue',
    description: 'Tests check that code behaves as expected, including when inputs are unusual or invalid.',
    example: 'A test might check that an empty order has a total of zero.' },
  { name: 'Dependencies', icon: GitFork, color: 'blue',
    description: 'Dependencies are the modules, functions, or libraries that a piece of code relies on.',
    example: 'An invoice generator might depend on a PDF library and a currency formatter.' },
] as const

export default function CodingLandmarks({ children }: { children: ReactNode }) {
  const [selection, setSelection] = useState<{ landmark: typeof landmarks[number] }>()
  const selected = selection?.landmark
  const SelectedIcon = selected?.icon ?? Signpost
  const detail = useRef<HTMLElement>(null)

  useLayoutEffect(() => {
    if (selection) detail.current?.scrollIntoView({ block: 'nearest' })
  }, [selection])

  return <section className="survey-intro" aria-labelledby="atlas-heading">
    {children}
    <ul className="landmark-trail" aria-label="Coding landmarks">
      {landmarks.map(landmark => {
        const Icon = landmark.icon
        return <li key={landmark.name}>
          <button className={'landmark-stop landmark-' + landmark.color} type="button"
            aria-pressed={selected === landmark} aria-controls="landmark-detail" onClick={() => setSelection({ landmark })}>
            <span className="landmark-marker"><Icon size={18} aria-hidden="true" /></span>
            <span className="landmark-label">{landmark.name}</span>
          </button>
        </li>
      })}
    </ul>
    <aside ref={detail} className={'landmark-detail surface landmark-' + (selected?.color ?? 'green')}
      id="landmark-detail" aria-live="polite" aria-atomic="true">
      <h2><SelectedIcon size={20} aria-hidden="true" />{selected?.name ?? 'Landmark guide'}</h2>
      <p>{selected?.description ?? 'Select a landmark to see its definition and an example.'}</p>
      {selected && <p className="landmark-example">{selected.example}</p>}
    </aside>
  </section>
}
