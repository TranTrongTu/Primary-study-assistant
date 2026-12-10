import { useState, useEffect, useCallback, useRef } from 'react';
import * as api from '../api/studyActivityApi'; 
import { parseBackendError, logBackendError, setErrorFromParsed } from "../../../utils/backendError";

export const useOpenEnded = (studyActivityId) => {
    const [activityData, setActivityData] = useState(null);
    const [isLoading, setIsLoading] = useState(false);
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [error, setError] = useState(null);
    const [saveState, setSaveState] = useState('idle'); // 'idle' | 'saved' | 'error'
    const latestRequest = useRef(0);
    const unsaved = useRef(new Map()); // item id -> text not yet on the server
    const timers = useRef(new Map());
    const saveQueue = useRef(Promise.resolve());

    // Hàm lấy toàn bộ thông tin bài tập (API GET)
    const fetchActivityData = useCallback(async () => {
        const request = ++latestRequest.current;
        if (!studyActivityId) return;
        setIsLoading(true);
        setError(null);
        try {
            const data = await api.getStudyActivityComplete(studyActivityId);
            if (data && data.items) {
                data.items.sort((a, b) => a.id - b.id);
            }
            if (request === latestRequest.current) setActivityData(data);
        } catch (err) {
            if (request !== latestRequest.current) return;
            // [ĐỒNG BỘ] Sử dụng utility chuẩn
            const parsed = parseBackendError(err, "Không thể tải bài tập lúc này. Bé thử lại sau nhé!");
            logBackendError("useOpenEnded.fetchActivityData", parsed);
            setErrorFromParsed(setError, parsed);
        } finally {
            if (request === latestRequest.current) setIsLoading(false);
        }
    }, [studyActivityId]);

    // Saves run one after another, so an older text never overwrites a newer one
    const flushDraft = useCallback((itemId) => {
        clearTimeout(timers.current.get(itemId));
        if (!unsaved.current.has(itemId)) return;
        const text = unsaved.current.get(itemId);
        unsaved.current.delete(itemId);
        saveQueue.current = saveQueue.current.then(async () => {
            try {
                await api.answerExerciseItem(itemId, text);
                setSaveState('saved');
            } catch (err) {
                if (!unsaved.current.has(itemId)) unsaved.current.set(itemId, text);
                setSaveState('error');
                logBackendError("useOpenEnded.saveDraft", parseBackendError(err));
            }
        });
    }, []);

    const flushAll = useCallback(() => {
        [...unsaved.current.keys()].forEach(flushDraft);
        return saveQueue.current;
    }, [flushDraft]);

    const saveAnswerDraft = useCallback((itemId, text) => {
        unsaved.current.set(itemId, text);
        setSaveState('idle');
        clearTimeout(timers.current.get(itemId));
        timers.current.set(itemId, setTimeout(() => flushDraft(itemId), 1000));
    }, [flushDraft]);

    useEffect(() => {
        setActivityData(null);
        setError(null);
        setSaveState('idle');
        fetchActivityData();
        return () => { flushAll(); };
    }, [fetchActivityData, flushAll]);

    useEffect(() => {
        const warn = (event) => {
            if (unsaved.current.size > 0) {
                flushAll();
                event.preventDefault();
            }
        };
        window.addEventListener('beforeunload', warn);
        return () => window.removeEventListener('beforeunload', warn);
    }, [flushAll]);

    const submitActivity = async () => {
        if (!studyActivityId) return;
        setIsSubmitting(true);
        setError(null);
        try {
            await flushAll();
            if (unsaved.current.size > 0) {
                setError({ message: "Chưa lưu được câu trả lời nên chưa nộp bài. Bé thử lại nhé!", type: "warning" });
                return;
            }
            await api.submitExerciseActivity(studyActivityId);
            await fetchActivityData();
        } catch (err) {
            // [ĐỒNG BỘ] Sử dụng utility chuẩn
            const parsed = parseBackendError(err, "Có lỗi khi nộp bài. Bé kiểm tra lại kết nối mạng nha!");
            logBackendError("useOpenEnded.submitActivity", parsed);
            setErrorFromParsed(setError, parsed);
        } finally {
            setIsSubmitting(false);
        }
    };

    return {
        activityData,
        isLoading,
        isSubmitting,
        error,
        clearError: () => setError(null),
        saveAnswerDraft,
        flushDraft,
        saveState,
        submitActivity,
        refreshData: fetchActivityData
    };
};