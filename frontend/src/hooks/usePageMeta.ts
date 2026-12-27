import { useEffect } from 'react'

/**
 * Set the tab title and the meta description while a page is shown, and put the old ones back
 * when it goes away. The static values in index.html are what crawlers that skip JavaScript see.
 */
export function usePageMeta(title: string, description: string) {
  useEffect(() => {
    const previousTitle = document.title
    let tag = document.head.querySelector<HTMLMetaElement>('meta[name="description"]')
    const created = tag === null
    const previousDescription = tag?.content ?? ''
    if (!tag) {
      tag = document.createElement('meta')
      tag.name = 'description'
      document.head.appendChild(tag)
    }
    document.title = title
    tag.content = description
    return () => {
      document.title = previousTitle
      if (created) tag.remove()
      else tag.content = previousDescription
    }
  }, [title, description])
}
