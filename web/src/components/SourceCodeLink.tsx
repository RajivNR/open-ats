/**
 * The AGPL's source offer. Everyone who uses openATS over a network, candidates
 * included, can get the source of the version they are using. The server sends
 * them to SOURCE_CODE_URL, so a changed copy can offer its own.
 */
export function SourceCodeLink() {
  return <a href="/api/source" target="_blank" rel="noopener noreferrer">Source code</a>;
}
