/**
 * Plain-language names for the nodes of the conversation graph
 * (backend/src/supportops/graph/builder.py). The real chat can map a node name to a label here
 * instead of inventing its own wording.
 */
export const GRAPH_STEP_LABELS: Record<string, string> = {
  classify_intent: 'Work out what the customer wants',
  rag_answer: 'Answer from the documents',
  order_agent: 'Decide which order tool to call',
  order_tools: 'Look up the order',
  collect_details: 'Collect the order number and reason',
  refund_policy: 'Check the refund policy',
  approval_gate: 'Wait for a human to decide',
  execute_mock_refund: 'Issue the mock refund',
  notify_outcome: 'Tell the customer the outcome',
  escalate: 'Hand over to a person',
  fixed_reply: 'Send the fixed reply',
}
