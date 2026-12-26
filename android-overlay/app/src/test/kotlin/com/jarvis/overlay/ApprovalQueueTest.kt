package com.jarvis.overlay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ApprovalQueueTest {
    private val item = ApprovalItem("a", "tap", "{}", "confirm", "pending")
    private val other = item.copy(approvalId = "b")
    private val queue = ApprovalQueue().apply { snapshot(listOf(item, other)) }

    @Test
    fun allowOnceAfterCollapse_keepsOtherCardsAndAllowsRejection() {
        assertTrue(queue.choose(item, approved = true))
        assertTrue(queue.waitingForCollapse)
        assertFalse(queue.choose(item, approved = true))
        assertFalse(queue.choose(item, approved = false))
        assertEquals(listOf(other), queue.cards.toList())
        assertTrue(queue.finishCollapse(item))
        assertFalse(queue.finishCollapse(item))
        assertTrue(queue.choose(other, approved = false))
        assertFalse(queue.choose(other, approved = false))
        assertFalse(queue.finishCollapse(other))
    }

    @Test
    fun disconnectCancelsDelayedAllow_staleClickCannotAnswerNewCard() {
        queue.choose(item, approved = true)
        queue.disconnect()
        assertTrue(queue.cards.isEmpty())
        val fresh = item.copy()
        queue.snapshot(listOf(fresh))
        assertFalse(queue.choose(item, approved = true))
        assertTrue(queue.choose(fresh, approved = true))
        assertFalse(queue.finishCollapse(item))
        assertTrue(queue.finishCollapse(fresh))
    }

    @Test
    fun reconnectDoesNotReplaySentDecisions() {
        queue.choose(item, approved = true)
        queue.finishCollapse(item)
        queue.choose(other, approved = false)
        queue.disconnect()
        queue.snapshot(listOf(item.copy(), other.copy()))
        assertTrue(queue.cards.isEmpty())
    }

    @Test
    fun remoteResolutionOrChangedRequestInvalidatesDelayedAllow() {
        queue.choose(item, approved = true)
        queue.resolve(item.approvalId)
        assertFalse(queue.finishCollapse(item))
        queue.choose(other, approved = true)
        val changed = other.copy(action = "swipe")
        queue.snapshot(listOf(changed))
        assertFalse(queue.finishCollapse(other))
        assertTrue(queue.choose(changed, approved = false))
    }
}
