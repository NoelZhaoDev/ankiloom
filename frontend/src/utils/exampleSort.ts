import type { ExampleCandidate } from '../api/client'

export type ExampleSortMode = 'mixed' | 'grouped'

/**
 * Interleave dictionary examples round-robin across sources so a single prolific
 * dictionary does not push all other dictionaries' examples onto later pages.
 * Keeps each dictionary's internal priority/native-audio-first order intact, and
 * keeps LLM-generated examples appended at the end so pressing `G` jumps right to them.
 */
export function orderExamples(
  examples: ExampleCandidate[],
  mode: ExampleSortMode,
): ExampleCandidate[] {
  if (mode === 'grouped' || examples.length <= 1) {
    return examples
  }

  const dictBuckets = new Map<string, ExampleCandidate[]>()
  const llmExamples: ExampleCandidate[] = []

  for (const ex of examples) {
    const key = (ex.source_dict || ex.source || 'unknown').trim()
    if (key === 'llm_generated') {
      llmExamples.push(ex)
      continue
    }
    const bucket = dictBuckets.get(key)
    if (bucket) {
      bucket.push(ex)
    } else {
      dictBuckets.set(key, [ex])
    }
  }

  const buckets = Array.from(dictBuckets.values())
  if (buckets.length <= 1) {
    return examples
  }

  const interleaved: ExampleCandidate[] = []
  let round = 0
  let added = true
  while (added) {
    added = false
    for (const bucket of buckets) {
      if (round < bucket.length) {
        interleaved.push(bucket[round])
        added = true
      }
    }
    round += 1
  }

  return [...interleaved, ...llmExamples]
}

export interface SenseLinkedExamplesResult {
  examples: ExampleCandidate[]
  matchedIds: Set<string>
  matchedCount: number
  fallbackToAll: boolean
}

/**
 * Link checked structured senses with example candidates via `sense_key`.
 * - Default (`onlyMatched = false`): stably pins sense-matched examples to the top.
 * - Filtered (`onlyMatched = true`): shows only matched examples, falling back to all
 *   examples when matchedCount === 0 to prevent an empty screen on senses without examples.
 */
export function applySenseExampleLinkage(
  orderedExamples: ExampleCandidate[],
  selectedSenseKeys: ReadonlySet<string>,
  onlyMatched: boolean,
): SenseLinkedExamplesResult {
  if (selectedSenseKeys.size === 0) {
    return {
      examples: orderedExamples,
      matchedIds: new Set<string>(),
      matchedCount: 0,
      fallbackToAll: false,
    }
  }

  const matched: ExampleCandidate[] = []
  const unmatched: ExampleCandidate[] = []
  const matchedIds = new Set<string>()

  for (const ex of orderedExamples) {
    const key = ex.sense_key?.trim()
    if (key && selectedSenseKeys.has(key)) {
      matched.push(ex)
      matchedIds.add(ex.id)
    } else {
      unmatched.push(ex)
    }
  }

  if (onlyMatched) {
    if (matched.length > 0) {
      return {
        examples: matched,
        matchedIds,
        matchedCount: matched.length,
        fallbackToAll: false,
      }
    }
    return {
      examples: orderedExamples,
      matchedIds,
      matchedCount: 0,
      fallbackToAll: true,
    }
  }

  return {
    examples: [...matched, ...unmatched],
    matchedIds,
    matchedCount: matched.length,
    fallbackToAll: false,
  }
}
