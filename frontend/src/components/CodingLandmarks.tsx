import { Boxes, Braces, FlaskConical, GitFork, Layers3, Signpost } from 'lucide-react'

const landmarks = [
  { name: 'Modules', icon: Boxes, color: 'green' },
  { name: 'Functions', icon: Braces, color: 'green' },
  { name: 'Classes', icon: Layers3, color: 'yellow' },
  { name: 'API routes', icon: Signpost, color: 'yellow' },
  { name: 'Tests', icon: FlaskConical, color: 'blue' },
  { name: 'Dependencies', icon: GitFork, color: 'blue' },
] as const

const routes = [
  { size: 'wide', viewBox: '0 0 600 100', path: 'M50 25 C85 25 115 12 150 25 S215 50 250 38 S315 26 350 38 S415 38 450 25 S515 12 550 25' },
  { size: 'narrow', viewBox: '0 0 300 168', path: 'M50 25 C85 25 115 14 150 25 S215 25 250 25 C286 25 286 53 286 70 S286 115 250 115 C215 115 185 126 150 115 S85 104 50 115' },
] as const

export default function CodingLandmarks() {
  return <div className="landmark-route">
    {routes.map(({ size, viewBox, path }) => (
      <svg key={size} className={'landmark-road landmark-road-' + size} viewBox={viewBox}
        preserveAspectRatio="none" aria-hidden="true" focusable="false">
        <path className="landmark-road-outline" d={path} vectorEffect="non-scaling-stroke" />
        <path className="landmark-road-surface" d={path} vectorEffect="non-scaling-stroke" />
      </svg>
    ))}
    <ul className="landmark-trail" aria-label="Coding landmarks">
    {landmarks.map(({ name, icon: Icon, color }) => (
      <li key={name}>
        <span className={'landmark-stop landmark-' + color}>
          <span className="landmark-marker"><Icon size={18} aria-hidden="true" /></span>
          <span className="landmark-label">{name}</span>
        </span>
      </li>
    ))}
    </ul>
  </div>
}
