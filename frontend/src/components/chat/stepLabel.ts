import type { Step } from '@/api/chat'

/** The words for one tool step. Neutral where the outcome is ambiguous (see request_refund). */
export function stepLabel(step: Step): { text: string; problem: boolean } {
  if (step.status === 'error') return { text: "Couldn't complete this step", problem: true }
  switch (step.name) {
    case 'lookup_order':
      return { text: 'Looked up the order', problem: false }
    case 'list_orders':
      return { text: 'Checked your orders', problem: false }
    case 'create_ticket':
      return { text: 'Created a support ticket', problem: false }
    case 'execute_mock_refund':
      return step.status === 'ok'
        ? { text: 'Refund completed (demo)', problem: false }
        : { text: 'Refund not completed', problem: true }
    case 'request_refund':
      // "ok" also covers "order not found", so the ok wording claims nothing about the result.
      return step.status === 'refused'
        ? { text: 'Refund rules not met', problem: true }
        : { text: 'Checked the refund request', problem: false }
    default:
      return { text: "Couldn't complete this step", problem: true }
  }
}
