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
