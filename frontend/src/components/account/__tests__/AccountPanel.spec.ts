import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AccountPanel from '../AccountPanel.vue'
import { useAuthStore, type User } from '@/stores/auth'

vi.mock('@/utils/hardNavigate', () => ({ hardNavigate: vi.fn(), isLeaving: () => false }))
import { hardNavigate } from '@/utils/hardNavigate'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function person(extra: Partial<User> = {}): User {
  return {
    id: 7,
    username: 'robin',
    display_name: 'Robin Example',
    is_admin: false,
    preferences: { dashboard_fields: ['kind'] },
    email: 'robin@example.com',
    email_verified: true,
    ...extra,
  }
}

describe('AccountPanel', () => {
  const fetchMock = vi.fn()
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal('fetch', fetchMock)
    fetchMock.mockReset()
    vi.mocked(hardNavigate).mockReset()
    // jsdom has no <dialog> methods.
    HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
      this.setAttribute('open', '')
    }
    HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
      this.removeAttribute('open')
    }
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.unstubAllGlobals()
  })

  function mountAs(user: User): VueWrapper {
    useAuthStore().user = user
    wrapper = mount(AccountPanel, { attachTo: document.body })
    return wrapper
  }

  function lastCall(): { url: string; method: string; body: unknown } {
    const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
    return { url, method: init.method ?? 'GET', body: init.body ? JSON.parse(String(init.body)) : undefined }
  }

  describe('the email card', () => {
    it('shows a confirmed address, with nothing to send', () => {
      const w = mountAs(person())
      const card = w.get('[data-testid="account-email"]')
      expect(card.text()).toContain('robin@example.com')
      expect(card.get('[data-testid="account-email-state"]').text()).toBe('Confirmed')
      expect(card.find('[data-testid="account-resend"]').exists()).toBe(false)
    })

    it('sends the link again for an address not yet confirmed, and says where it went', async () => {
      fetchMock.mockResolvedValue(new Response(null, { status: 202 }))
      const w = mountAs(person({ email_verified: false }))
      expect(w.get('[data-testid="account-email-state"]').text()).toBe('Not confirmed yet')

      await w.get('[data-testid="account-resend"]').trigger('click')
      await flushPromises()

      expect(lastCall()).toEqual({
        url: '/api/auth/verify-email/resend',
        method: 'POST',
        body: { email: 'robin@example.com' },
      })
      expect(w.get('[data-testid="account-resend-status"]').text()).toContain('A new link is on its way to robin@example.com')
    })

    it('passes on the server\'s wait when the link was sent too often', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'Wait 10 minutes before asking again.' }, 429))
      const w = mountAs(person({ email_verified: false }))
      await w.get('[data-testid="account-resend"]').trigger('click')
      await flushPromises()
      expect(w.get('[data-testid="account-resend-status"]').text()).toContain('Wait 10 minutes')
    })

    it('says plainly when the account has no address', () => {
      const w = mountAs(person({ email: null, email_verified: false }))
      expect(w.get('[data-testid="account-email"]').text()).toContain('This account has no email address.')
      expect(w.find('[data-testid="account-email-state"]').exists()).toBe(false)
    })
  })

  describe('the change password card', () => {
    async function change(w: VueWrapper, current: string, next: string): Promise<void> {
      await w.get('#current-password').setValue(current)
      await w.get('#account-new-password').setValue(next)
      await w.get('[data-testid="account-password-form"]').trigger('submit')
      await flushPromises()
    }

    it('changes the password and says the other devices were signed out', async () => {
      fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
      const w = mountAs(person())
      await change(w, 'old words here and there', 'four new random words')

      expect(lastCall()).toEqual({
        url: '/api/auth/password',
        method: 'POST',
        body: { current_password: 'old words here and there', new_password: 'four new random words' },
      })
      expect(w.get('[data-testid="account-password-done"]').text()).toContain('Every other device was signed out.')
      expect((w.get('#current-password').element as HTMLInputElement).value).toBe('')
      expect((w.get('#account-new-password').element as HTMLInputElement).value).toBe('')
    })

    it('puts a wrong current password on its field', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'That is not your current password.' }, 403))
      const w = mountAs(person())
      await change(w, 'wrong', 'four new random words')
      expect(w.get('#current-password-error').text()).toContain('That is not your current password.')
    })

    it('puts the policy\'s reason on the new password', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'Use at least 15 characters.' }, 422))
      const w = mountAs(person())
      await change(w, 'old words here and there', 'short')
      expect(w.get('#account-new-password-error').text()).toContain('Use at least 15 characters.')
    })

    it('asks for both passwords before sending anything', async () => {
      const w = mountAs(person())
      await change(w, '', '')
      expect(w.get('#current-password-error').text()).toContain('Enter your current password')
      expect(w.get('#account-new-password-error').text()).toContain('Enter a new password')
      expect(fetchMock).not.toHaveBeenCalled()
    })
  })

  describe('the delete card', () => {
    async function askToDelete(w: VueWrapper, password = 'my words here and there'): Promise<void> {
      await w.get('#delete-password').setValue(password)
      await w.get('[data-testid="account-delete-form"]').trigger('submit')
      await flushPromises()
    }

    it('says what goes before anything is asked', () => {
      const w = mountAs(person())
      const card = w.get('[data-testid="account-delete"]')
      expect(card.get('h2').text()).toBe('Delete your account')
      expect(card.text()).toContain('Every household where you are the only member, with every document in it.')
      expect(card.text()).toContain('documents, notes and comments stay, with no name on them')
      expect(card.text()).toContain('make one of them an owner first')
    })

    it('asks for the password first, and sends nothing without it', async () => {
      const w = mountAs(person())
      await askToDelete(w, '')
      expect(w.get('#delete-password-error').text()).toContain('Enter your password')
      expect(fetchMock).not.toHaveBeenCalled()
      expect(document.querySelector('dialog[open]')).toBeNull()
    })

    it('asks once more, and cancelling deletes nothing', async () => {
      const w = mountAs(person())
      await askToDelete(w)
      const dialog = document.querySelector('dialog[open]')
      expect(dialog?.textContent).toContain('Delete your account for good?')

      ;(document.querySelector('[data-testid="confirm-cancel"]') as HTMLButtonElement).click()
      await flushPromises()
      expect(fetchMock).not.toHaveBeenCalled()
      expect(hardNavigate).not.toHaveBeenCalled()
    })

    it('deletes the account with the password, then loads the sign-in page afresh', async () => {
      fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
      const w = mountAs(person())
      await askToDelete(w)
      ;(document.querySelector('[data-testid="confirm-accept"]') as HTMLButtonElement).click()
      await flushPromises()

      expect(lastCall()).toEqual({ url: '/api/auth/me', method: 'DELETE', body: { password: 'my words here and there' } })
      expect(hardNavigate).toHaveBeenCalledWith('/login')
    })

    it.each([
      [403, 'That is not your password, so your account was not deleted.', '#delete-password-error'],
      [409, 'Make another member an owner of Garden first.', '[data-testid="account-delete-error"]'],
    ])('shows the server\'s words on a %i, and the account stays', async (status, detail, where) => {
      fetchMock.mockResolvedValue(jsonResponse({ detail }, status))
      const w = mountAs(person())
      await askToDelete(w)
      ;(document.querySelector('[data-testid="confirm-accept"]') as HTMLButtonElement).click()
      await flushPromises()

      expect(w.get(where).text()).toContain(detail)
      expect(hardNavigate).not.toHaveBeenCalled()
      expect(document.querySelector('dialog[open]')).toBeNull()
    })

    it('says the account was not deleted when the service fails', async () => {
      fetchMock.mockResolvedValue(jsonResponse({ detail: 'boom' }, 500))
      const w = mountAs(person())
      await askToDelete(w)
      ;(document.querySelector('[data-testid="confirm-accept"]') as HTMLButtonElement).click()
      await flushPromises()
      expect(w.get('[data-testid="account-delete-error"]').text()).toBe(
        'Your account was not deleted. The service did not answer. Try again.',
      )
    })
  })

  describe('for a demo account', () => {
    it('offers no password change and no deletion: it has no password, and the reset deletes it', () => {
      const w = mountAs(person({ is_demo: true, email: null, email_verified: false }))
      expect(w.find('[data-testid="account-password-form"]').exists()).toBe(false)
      expect(w.find('#account-password-title').exists()).toBe(false)
      expect(w.find('[data-testid="account-delete"]').exists()).toBe(false)
      expect(w.find('[data-testid="account-delete-dialog"]').exists()).toBe(false)
      expect(w.get('[data-testid="account-email"]').text()).toContain('This account has no email address.')
    })

    it('still offers both to an account that is not a demo one', () => {
      const w = mountAs(person({ is_demo: false }))
      expect(w.find('[data-testid="account-password-form"]').exists()).toBe(true)
      expect(w.find('[data-testid="account-delete"]').exists()).toBe(true)
    })
  })
})
