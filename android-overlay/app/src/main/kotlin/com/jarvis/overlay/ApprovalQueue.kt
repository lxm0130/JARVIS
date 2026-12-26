package com.jarvis.overlay

/** Main-thread only. A local allow is queued until the sheet has given up focus. */
internal class ApprovalQueue {
    private val pending = linkedMapOf<String, ApprovalItem>()
    private val submitted = mutableSetOf<String>()
    private var queued: ApprovalItem? = null

    val cards get() = pending.values
    val waitingForCollapse get() = queued != null

    fun add(item: ApprovalItem) {
        val id = item.approvalId
        if (id.isNotBlank() && item.status == "pending" && id !in submitted && id != queued?.approvalId) {
            pending[id] = item
        }
    }

    fun disconnect() {
        pending.clear()
        queued = null // Never replay an unsent decision on a new connection.
    }

    fun snapshot(items: List<ApprovalItem>) {
        pending.clear()
        val ids = items.mapTo(mutableSetOf()) { it.approvalId }
        submitted.retainAll(ids)
        queued?.let { if (it !in items) queued = null }
        items.forEach(::add)
    }

    fun resolve(id: String): Boolean {
        if (queued?.approvalId == id) queued = null
        submitted.remove(id)
        return pending.remove(id) != null
    }

    fun choose(item: ApprovalItem, approved: Boolean): Boolean {
        val id = item.approvalId
        if (waitingForCollapse || pending[id] !== item) return false
        pending.remove(id)
        if (approved) queued = item else submitted.add(id)
        return true
    }

    fun finishCollapse(item: ApprovalItem): Boolean {
        if (queued !== item) return false
        queued = null
        return submitted.add(item.approvalId)
    }
}
