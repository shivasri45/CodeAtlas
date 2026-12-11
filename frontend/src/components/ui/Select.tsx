import { Check, ChevronDown, Search } from 'lucide-react'
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { cn } from '../../lib/utils'

export interface SelectOption {
  value: string
  label: string
  disabled?: boolean
}

export interface SelectProps {
  value: string
  onChange: (value: string) => void
  options: SelectOption[]
  placeholder?: string
  ariaLabel?: string
  ariaLabelledBy?: string
  icon?: ReactNode
  className?: string
  menuClassName?: string
  size?: 'sm' | 'md'
  monospace?: boolean
  searchable?: boolean
  searchPlaceholder?: string
  disabled?: boolean
  required?: boolean
  minMenuWidth?: number
}

export function Select({
  value,
  onChange,
  options,
  placeholder = 'Select…',
  ariaLabel,
  ariaLabelledBy,
  icon,
  className,
  menuClassName,
  size = 'md',
  monospace = false,
  searchable = false,
  searchPlaceholder = 'Filter options…',
  disabled = false,
  required = false,
  minMenuWidth = 180,
}: SelectProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(-1)
  const [coords, setCoords] = useState<{
    top: number
    left: number
    width: number
    maxHeight: number
    placement: 'bottom' | 'top'
  }>({ top: 0, left: 0, width: 200, maxHeight: 280, placement: 'bottom' })

  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const listboxId = useId()

  const selectedOption = useMemo(
    () => options.find(opt => opt.value === value),
    [options, value],
  )

  const filteredOptions = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!searchable || !q) return options
    return options.filter(
      opt => opt.label.toLowerCase().includes(q) || opt.value.toLowerCase().includes(q),
    )
  }, [options, query, searchable])

  function updatePosition() {
    const trigger = triggerRef.current
    if (!trigger) return
    const rect = trigger.getBoundingClientRect()
    const viewportW = window.innerWidth
    const viewportH = window.innerHeight
    const gap = 6
    const desiredWidth = Math.min(Math.max(rect.width, minMenuWidth), viewportW - 16)
    const spaceBelow = viewportH - rect.bottom - gap - 8
    const spaceAbove = rect.top - gap - 8
    const openUp = spaceBelow < 180 && spaceAbove > spaceBelow
    const maxHeight = Math.max(120, Math.min(300, openUp ? spaceAbove : spaceBelow))
    const left = Math.max(8, Math.min(rect.left, viewportW - desiredWidth - 8))
    const top = openUp ? rect.top - gap : rect.bottom + gap

    setCoords({
      top,
      left,
      width: desiredWidth,
      maxHeight,
      placement: openUp ? 'top' : 'bottom',
    })
  }

  useLayoutEffect(() => {
    if (!open) return
    updatePosition()
    const selectedIdx = filteredOptions.findIndex(opt => opt.value === value && !opt.disabled)
    setActiveIndex(selectedIdx >= 0 ? selectedIdx : filteredOptions.findIndex(opt => !opt.disabled))
    if (searchable) {
      requestAnimationFrame(() => searchRef.current?.focus())
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node | null
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return
      setOpen(false)
    }
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    const onViewportChange = (event: Event) => {
      if (event.type === 'scroll' && menuRef.current?.contains(event.target as Node)) return
      updatePosition()
    }

    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    window.addEventListener('resize', onViewportChange)
    window.addEventListener('scroll', onViewportChange, true)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('resize', onViewportChange)
      window.removeEventListener('scroll', onViewportChange, true)
    }
  }, [open])

  useEffect(() => {
    if (!open) setQuery('')
  }, [open])

  useEffect(() => {
    if (!open || activeIndex < 0) return
    const item = listRef.current?.children[activeIndex] as HTMLElement | undefined
    item?.scrollIntoView({ block: 'nearest' })
  }, [open, activeIndex])

  function selectValue(next: string) {
    onChange(next)
    setOpen(false)
    triggerRef.current?.focus()
  }

  function moveActive(delta: number) {
    if (!filteredOptions.length) return
    let idx = activeIndex
    for (let i = 0; i < filteredOptions.length; i++) {
      idx = (idx + delta + filteredOptions.length) % filteredOptions.length
      if (!filteredOptions[idx].disabled) {
        setActiveIndex(idx)
        return
      }
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (disabled) return
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
        event.preventDefault()
        setOpen(true)
      }
      return
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      moveActive(1)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      moveActive(-1)
    } else if (event.key === 'Home') {
      event.preventDefault()
      setActiveIndex(filteredOptions.findIndex(opt => !opt.disabled))
    } else if (event.key === 'End') {
      event.preventDefault()
      for (let i = filteredOptions.length - 1; i >= 0; i--) {
        if (!filteredOptions[i].disabled) {
          setActiveIndex(i)
          break
        }
      }
    } else if (event.key === 'Enter') {
      const opt = filteredOptions[activeIndex]
      if (opt && !opt.disabled) {
        event.preventDefault()
        selectValue(opt.value)
      }
    } else if (event.key === 'Tab') {
      setOpen(false)
    }
  }

  const displayLabel = selectedOption ? selectedOption.label : placeholder

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listboxId : undefined}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-required={required || undefined}
        disabled={disabled}
        data-open={open ? 'true' : 'false'}
        data-size={size}
        className={cn(
          'ca-select-trigger',
          size === 'sm' && 'ca-select-sm',
          monospace && 'ca-select-mono',
          !selectedOption && 'ca-select-placeholder',
          className,
        )}
        onClick={() => !disabled && setOpen(prev => !prev)}
        onKeyDown={handleKeyDown}
      >
        {icon && <span className="ca-select-icon" aria-hidden="true">{icon}</span>}
        <span className="ca-select-value" title={displayLabel}>{displayLabel}</span>
        <ChevronDown className="ca-select-chevron" size={size === 'sm' ? 13 : 14} aria-hidden="true" />
      </button>

      {open && createPortal(
        <div
          ref={menuRef}
          className={cn('ca-select-popover', monospace && 'ca-select-mono', menuClassName)}
          data-placement={coords.placement}
          style={{
            top: coords.top,
            left: coords.left,
            width: coords.width,
            transform: coords.placement === 'top' ? 'translateY(-100%)' : undefined,
          }}
          onKeyDown={handleKeyDown}
        >
          {searchable && (
            <div className="ca-select-search">
              <Search size={13} aria-hidden="true" />
              <input
                ref={searchRef}
                type="text"
                value={query}
                placeholder={searchPlaceholder}
                aria-label={searchPlaceholder}
                onChange={event => {
                  setQuery(event.target.value)
                  setActiveIndex(0)
                }}
              />
            </div>
          )}
          <div
            ref={listRef}
            id={listboxId}
            role="listbox"
            className="ca-select-list"
            style={{ maxHeight: coords.maxHeight }}
          >
            {filteredOptions.length === 0 ? (
              <div className="ca-select-empty">No matching options</div>
            ) : (
              filteredOptions.map((opt, idx) => {
                const isSelected = opt.value === value
                const isActive = idx === activeIndex
                return (
                  <button
                    key={opt.value + '::' + idx}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    disabled={opt.disabled}
                    data-active={isActive ? 'true' : 'false'}
                    data-selected={isSelected ? 'true' : 'false'}
                    className="ca-select-option"
                    onMouseEnter={() => !opt.disabled && setActiveIndex(idx)}
                    onClick={() => !opt.disabled && selectValue(opt.value)}
                  >
                    <span className="ca-select-option-label">{opt.label}</span>
                    {isSelected && <Check size={14} className="ca-select-check" aria-hidden="true" />}
                  </button>
                )
              })
            )}
          </div>
        </div>,
        document.body,
      )}
    </>
  )
}
