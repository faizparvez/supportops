import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { renderBold } from './bold'

function html(text: string): string {
  const { container } = render(<p>{renderBold(text)}</p>)
  return container.innerHTML
}

describe('renderBold', () => {
  it('renders **x** as a strong element', () => {
    expect(html('Your order **VO-10001** shipped.')).toBe(
      '<p>Your order <strong>VO-10001</strong> shipped.</p>',
    )
  })

  it('renders several bold parts', () => {
    expect(html('**a** and **b**')).toBe('<p><strong>a</strong> and <strong>b</strong></p>')
  })

  it('shows markup as literal text, never as elements', () => {
    // React escapes text nodes: the angle brackets come back as entities, not as tags.
    expect(html('<script>alert(1)</script> and <b>x</b>')).toBe(
      '<p>&lt;script&gt;alert(1)&lt;/script&gt; and &lt;b&gt;x&lt;/b&gt;</p>',
    )
    expect(html('**<b>x</b>**')).toBe('<p><strong>&lt;b&gt;x&lt;/b&gt;</strong></p>')
  })

  it('leaves an unpaired ** as it is', () => {
    expect(html('5 ** 3 is big')).toBe('<p>5 ** 3 is big</p>')
    expect(html('**never closed')).toBe('<p>**never closed</p>')
  })

  it('returns plain text unchanged', () => {
    expect(html('Just words.')).toBe('<p>Just words.</p>')
  })
})
