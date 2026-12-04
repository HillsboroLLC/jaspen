import React, { forwardRef } from 'react';
import './Button.css';

// The one action button (PEM-DS section 5). Shape is shared; each button keeps its color role
// through `variant`. Tags, badges, filter chips and provider controls are not buttons.
// Presentation variants, same shape, focus and target rules:
//   text  an action or link set inline in running text or a table cell; keeps the text's flow
//         and takes a 44px hit area without moving the line.
//   tile  a card- or row-shaped action (a filterable figure, an exception row, a drop zone).
const VARIANTS = new Set(['primary', 'brand', 'secondary', 'accent-outline', 'quiet', 'danger', 'text', 'tile']);
const SIZES = new Set(['sm', 'md', 'lg']);

const Button = forwardRef(function Button({
  variant = 'secondary',
  size = 'md',
  as = 'button',
  type = 'button',
  loading = false,
  disabled = false,
  iconOnly = false,
  className = '',
  onClick,
  children,
  ...rest
}, ref) {
  if (iconOnly && !rest['aria-label'] && process.env.NODE_ENV !== 'production') {
    // eslint-disable-next-line no-console
    console.error('Button: an icon-only button needs an aria-label.');
  }
  const classes = [
    'j-btn',
    `j-btn--${VARIANTS.has(variant) ? variant : 'secondary'}`,
    `j-btn--${SIZES.has(size) ? size : 'md'}`,
    iconOnly ? 'j-btn--icon' : '',
    loading ? 'is-loading' : '',
    className,
  ].filter(Boolean).join(' ');
  const inactive = disabled || loading;
  const handleClick = (event) => {
    if (inactive) {
      event.preventDefault();
      return;
    }
    onClick?.(event);
  };

  if (as === 'a') {
    return (
      <a
        ref={ref}
        className={classes}
        aria-disabled={inactive || undefined}
        aria-busy={loading || undefined}
        tabIndex={disabled ? -1 : rest.tabIndex}
        onClick={handleClick}
        {...rest}
      >
        {children}
      </a>
    );
  }
  return (
    <button
      ref={ref}
      // eslint-disable-next-line react/button-has-type
      type={type}
      className={classes}
      disabled={disabled}
      aria-disabled={loading || undefined}
      aria-busy={loading || undefined}
      onClick={handleClick}
      {...rest}
    >
      {children}
    </button>
  );
});

export default Button;
