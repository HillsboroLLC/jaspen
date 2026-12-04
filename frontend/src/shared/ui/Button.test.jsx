import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import Button from './Button';

it('renders a button of the given color role at the shared shape', () => {
  render(<Button variant="brand">Create account</Button>);
  const button = screen.getByRole('button', { name: 'Create account' });
  expect(button).toHaveAttribute('type', 'button');
  expect(button).toHaveClass('j-btn', 'j-btn--brand', 'j-btn--md');
});

it('falls back to secondary for an unknown variant', () => {
  render(<Button variant="sparkly">Go</Button>);
  expect(screen.getByRole('button', { name: 'Go' })).toHaveClass('j-btn--secondary');
});

it('ignores clicks while disabled or loading, keeping the label for assistive technology', () => {
  const onClick = jest.fn();
  const { rerender } = render(<Button disabled onClick={onClick}>Save</Button>);
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  rerender(<Button loading onClick={onClick}>Save</Button>);
  const button = screen.getByRole('button', { name: 'Save' });
  expect(button).toHaveAttribute('aria-busy', 'true');
  expect(button).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(button);
  expect(onClick).not.toHaveBeenCalled();
  rerender(<Button onClick={onClick}>Save</Button>);
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(onClick).toHaveBeenCalledTimes(1);
});

it('renders a link when as="a", disabled through aria-disabled', () => {
  const { rerender } = render(<Button as="a" href="/projects" variant="primary">Open</Button>);
  const link = screen.getByRole('link', { name: 'Open' });
  expect(link).toHaveAttribute('href', '/projects');
  expect(link).toHaveClass('j-btn--primary');
  rerender(<Button as="a" href="/projects" disabled>Open</Button>);
  expect(screen.getByRole('link', { name: 'Open' })).toHaveAttribute('aria-disabled', 'true');
});

it('names an icon-only button through aria-label', () => {
  render(<Button iconOnly aria-label="Close">×</Button>);
  expect(screen.getByRole('button', { name: 'Close' })).toHaveClass('j-btn--icon');
});

it('submits forms only when asked to', () => {
  render(<Button type="submit">Send</Button>);
  expect(screen.getByRole('button', { name: 'Send' })).toHaveAttribute('type', 'submit');
});

it('offers the text and tile presentations on the shared shape', () => {
  const { rerender } = render(<Button variant="text">3 pursued</Button>);
  expect(screen.getByRole('button', { name: '3 pursued' })).toHaveClass('j-btn', 'j-btn--text');
  rerender(<Button variant="tile" aria-pressed={false}>Pursued</Button>);
  expect(screen.getByRole('button', { name: 'Pursued' })).toHaveClass('j-btn', 'j-btn--tile');
});
