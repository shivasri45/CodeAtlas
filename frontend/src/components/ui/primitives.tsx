import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { forwardRef, type ButtonHTMLAttributes, type HTMLAttributes } from 'react'
import { cn } from '../../lib/utils'

const buttonVariants = cva('button', {
  variants: { variant: { default: 'button-primary', secondary: 'button-secondary', ghost: 'button-ghost' } },
  defaultVariants: { variant: 'default' },
})

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants> & { asChild?: boolean }
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, asChild, type = 'button', ...props }, ref) => {
    const Component = asChild ? Slot : 'button'
    return <Component ref={ref} type={type} className={cn(buttonVariants({ variant }), className)} {...props} />
  },
)
Button.displayName = 'Button'

export function Card({ className, ...props }: HTMLAttributes<HTMLElement>) {
  return <section className={cn('surface', className)} {...props} />
}

export function Note({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <p className={error ? 'note note-error' : 'note'} role={error ? 'alert' : undefined}>{children}</p>
}
